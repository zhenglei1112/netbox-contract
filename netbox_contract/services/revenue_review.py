"""Transactional automatic billing and draft review."""
from hashlib import sha256
import json
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from ..models import RevenueBillingRule, RevenueContract, RevenueReceivableBill, RevenueReceivableLine
from .revenue_generation import _add_months, calculate_receivable_batches
from .revenue_pricing import STAGE_TYPES, line_amount
from .revenue_pricing_state import recompute_bill_totals
from .revenue_stage_dates import stage_amount


def bill_version(bill, lines):
    values = [(l.pk, l.status, str(l.amount), str(l.sla_deduction), str(l.receivable_date),
               str(l.due_date), len(l.review_history), l.generation_paused) for l in lines]
    return sha256(json.dumps([bill.pk, bill.confirm_status, sorted(values)]).encode()).hexdigest()


@transaction.atomic
def generate_due(contract_id, today, *, reopen=None, user=None):
    from ..views import _persist_receivable_preview

    contract = RevenueContract.objects.select_for_update().get(pk=contract_id)
    if contract.status != 'effective':
        if reopen:
            raise ValidationError('仅生效合同可重新出账。')
        return 0, 0
    lines = list(contract.lines.filter(status='active'))
    rules = list(RevenueBillingRule.objects.filter(contract_line__in=lines, is_active=True, status='effective'))
    existing = list(RevenueReceivableLine.objects.filter(bill__contract=contract).select_related('bill'))
    allowed = {l.idempotent_key for l in existing if l.generation_paused and l.bill_id == reopen}
    if reopen and not allowed:
        raise ValidationError('该账单没有可重新出账的明细。')
    # Expand by service cycles, including future service billed in advance.
    advance = max([0] + [-(r.billing_month_offset or 0) for r in rules if r.rule_type == 'recurring'])
    retained = [l for l in existing if not (reopen and l.bill_id == reopen and l.generation_paused)]
    batches = calculate_receivable_batches(lines, rules, existing_lines=retained, today=today,
                                           scan_end=_add_months(today, advance + 12))
    rows = [batch.to_preview_row() for batch in batches if batch.can_generate
            and (not reopen or batch.idempotent_key in allowed)]
    row_keys = {row['idempotent_key'] for row in rows}
    if reopen:
        blocked = {
            batch.idempotent_key for batch in batches
            if batch.idempotent_key in allowed
            and not batch.can_generate
            and batch.skip_reason_code != 'already_exists'
        }
        resolved = allowed - blocked
        if not resolved:
            raise ValidationError('原账单批次暂不能重新出账，请核对规则、金额和日期。')
        # Keep matching but temporarily blocked batches paused for another attempt.
        RevenueReceivableLine.objects.filter(
            bill_id=reopen, generation_paused=True, idempotent_key__in=resolved,
        ).update(generation_paused=False)
    if not rows:
        return 0, 0
    bills = RevenueReceivableBill.objects.filter(contract=contract)
    before = bills.count()
    if user is not None:
        existing_bill_ids = set(bills.values_list('pk', flat=True))
    result = _persist_receivable_preview(contract, {'rows': rows}, 'draft')
    if user is not None:
        changed = {b.pk for b in result['bills']}
        for action, ids in [('change', changed & existing_bill_ids), ('add', changed - existing_bill_ids)]:
            if bills.restrict(user, action).filter(pk__in=ids).count() != len(ids):
                raise PermissionDenied
        created = RevenueReceivableLine.objects.filter(bill_id__in=changed, status='active', idempotent_key__in=row_keys)
        if created.restrict(user, 'add').count() != len(rows):
            raise PermissionDenied
        from ..models import RevenueBillingSegment
        segments = RevenueBillingSegment.objects.filter(receivable_line__in=created)
        if segments.restrict(user, 'add').count() != segments.count():
            raise PermissionDenied
    return bills.count() - before, result['created_lines']


def check_amount(line, amount):
    if amount < line.sla_deduction:
        raise ValidationError('修正金额不能低于本期 SLA 扣款。')
    if line.billing_rule.rule_type not in STAGE_TYPES:
        return
    item = line.contract_line
    billed = list(item.receivable_lines.filter(status='active').exclude(bill__confirm_status='canceled'))
    used = {l.billing_rule_id for l in billed}
    remaining = item.billing_rules.filter(is_active=True, status='effective', rule_type__in=STAGE_TYPES).exclude(pk__in=used)
    excess = (amount + sum(l.amount for l in billed if l.pk != line.pk)
              + sum(stage_amount(rule, item) for rule in remaining) - line_amount(item))
    if excess > 0:
        raise ValidationError(f'各期金额合计超出合同项金额 {excess:.2f} 元。')


def correct_line(bill, line, data, user):
    """Caller holds the contract lock and checked the rendered draft version."""
    amount, rec, due = (data[k] for k in ('amount', 'receivable_date', 'due_date'))
    if due < rec:
        raise ValidationError('到期日不能早于应收日。')
    if bill.confirm_status != 'draft' or line.status != 'active' or line.bill_id != bill.pk:
        raise ValidationError('仅可修正当前草稿中的有效明细。')
    check_amount(line, amount)

    def snapshot(amount, rec, due):
        return {'amount': str(amount), 'receivable_date': rec.isoformat(), 'due_date': due.isoformat()}

    old = snapshot(line.amount, line.receivable_date, line.due_date)
    new = snapshot(amount, rec, due)
    if amount == line.amount and rec == line.receivable_date and due == line.due_date:
        raise ValidationError('请先修改本期金额或日期。')
    target = bill
    if (rec, due) != (bill.receivable_date, bill.due_date):
        target = RevenueReceivableBill.objects.filter(contract_id=bill.contract_id, confirm_status='draft',
            billing_period=f'{rec:%Y-%m}', receivable_date=rec, due_date=due).first()
        if target is None:
            if not user.has_perm('netbox_contract.add_revenuereceivablebill'):
                raise PermissionDenied
            target = RevenueReceivableBill.objects.create(
                bill_code=f'AR-{rec:%Y%m%d}-{uuid4().hex}', contract_id=bill.contract_id,
                customer_id=bill.customer_id, project_id=bill.project_id, confirm_status='draft',
                receivable_date=rec, due_date=due, billing_period=f'{rec:%Y-%m}', amount=0,
                net_amount=0, invoice_status='uninvoiced', receipt_status='unpaid',
                ageing_status='not_due', risk_status='normal')
            if not RevenueReceivableBill.objects.restrict(user, 'add').filter(pk=target.pk).exists():
                raise PermissionDenied
    history = [*line.review_history, {'before': old, 'after': new, 'user_id': user.pk,
               'user': user.get_username(), 'time': timezone.now().isoformat(), 'reason': data['reason']}]
    if hasattr(line, 'snapshot'):
        line.snapshot()
    line.bill = target
    line.amount = amount
    line.receivable_date = rec
    line.due_date = due
    line.review_history = history
    line._review_correction = True
    try:
        line.save(update_fields=['bill', 'amount', 'receivable_date', 'due_date', 'review_history', 'last_updated'])
    finally:
        del line._review_correction
    if target.pk != bill.pk:
        if bill.lines.exists():
            recompute_bill_totals(bill.pk, audit=True)
        else:
            if not user.has_perm('netbox_contract.delete_revenuereceivablebill') or not (
                RevenueReceivableBill.objects.restrict(user, 'delete').filter(pk=bill.pk).exists()
            ):
                raise PermissionDenied
            bill.delete()
    return target
