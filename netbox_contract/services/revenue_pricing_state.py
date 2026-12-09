"""Transactional validation shared by models, forms, API and management commands."""

from contextlib import contextmanager
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone


from .revenue_pricing import (
    STAGE_TYPES,
    ZERO,
    line_amount,
    money,
    validate_pricing,
    validate_rule,
)


GUARDED_MODELS = frozenset(
    (
        'RevenueContractLine',
        'RevenueBillingRule',
        'RevenueReceivableBill',
        'RevenueReceivableLine',
    )
)


def models():
    from .. import models as plugin_models

    return plugin_models


def _old(instance):
    return type(instance).objects.filter(pk=instance.pk).first() if instance.pk else None


def _changed(instance, old, fields):
    return old and any(getattr(instance, f) != getattr(old, f) for f in fields)


def _active_lines(line):
    return (
        models()
        .RevenueReceivableLine.objects.filter(contract_line=line, status='active')
        .exclude(bill__confirm_status='canceled')
        .select_related('bill', 'billing_rule')
    )


def prepare_receivable_amounts(instance, old=None):
    """Derive net receivables and protect amounts already invoiced or collected."""
    if instance.amount is None:
        return
    try:
        deduction = Decimal(str(instance.sla_deduction)) if instance.sla_deduction is not None else None
    except InvalidOperation as exc:
        raise ValidationError({'sla_deduction': '请输入有效的SLA扣款金额。'}) from exc
    if deduction is None or not deduction.is_finite() or deduction < ZERO or deduction > instance.amount:
        raise ValidationError({'sla_deduction': 'SLA扣款必须大于或等于零，且不能超过原始金额。'})
    if money(deduction) != deduction:
        raise ValidationError({'sla_deduction': 'SLA扣款最多保留两位小数。'})
    instance.sla_deduction = deduction
    instance.net_amount = money(instance.amount - deduction)
    if type(instance).__name__ != 'RevenueReceivableLine':
        if not old and deduction != ZERO:
            raise ValidationError({'sla_deduction': '请在应收明细填写SLA扣款，账单自动汇总。'})
        return
    if old and old.sla_deduction != deduction:
        if old.status != 'active' or old.bill.confirm_status != 'draft':
            raise ValidationError({'sla_deduction': '仅待核对草稿可修改 SLA 扣款。'})
    if instance.pk:
        mapped = (instance.invoice_mappings.filter(status='active')
                  .aggregate(total=Sum('mapped_amount'))['total'] or ZERO)
        allocated = (instance.receipt_allocations.filter(status='active')
                     .aggregate(total=Sum('allocated_amount'))['total'] or ZERO)
        if instance.net_amount < max(mapped, allocated):
            raise ValidationError({'sla_deduction': '扣款后净额不能小于有效开票映射或回款分配金额。'})


def recompute_bill_totals(bill_id, *, audit=False):
    totals = models().RevenueReceivableLine.objects.filter(bill_id=bill_id, status='active').aggregate(
        amount=Sum('amount'), sla_deduction=Sum('sla_deduction'), net_amount=Sum('net_amount'),
    )
    totals = {key: total or ZERO for key, total in totals.items()}
    bills = models().RevenueReceivableBill.objects.filter(pk=bill_id)
    if audit:
        bill = bills.get()
        if hasattr(bill, 'snapshot'):
            bill.snapshot()
        for name, total in totals.items():
            setattr(bill, name, total)
        bill.save(update_fields=[*totals, 'last_updated'])
    else:
        bills.update(**totals)


def stage_batches(line, *, candidate=None):
    from .revenue_generation import calculate_receivable_batches
    return calculate_receivable_batches(
        [line], list(line.billing_rules.all()), existing_lines=list(_active_lines(line)),
        today=timezone.localdate(),
    )


def validate_instance(instance):
    """No writes: safe to call during form/API validation as well as under a lock."""
    name = type(instance).__name__
    old = _old(instance)
    if name in ('RevenueReceivableLine', 'RevenueReceivableBill'):
        prepare_receivable_amounts(instance, old)
    if name == 'RevenueContractLine':
        errors = validate_pricing(instance)
        if errors:
            raise ValidationError(errors)
        if old:
            fields = (
                'pricing_mode',
                'agreed_amount',
                'unit_price',
                'quantity',
                'unit',
                'contract_id',
                'contract_version_id',
                'project_id',
            )
            if _changed(instance, old, fields) and (
                _active_lines(old).exists()
            ):
                raise ValidationError('已有有效应收，合同项计价和归属不可修改。')
        if instance.pk:
            rules = list(instance.billing_rules.filter(is_active=True))
            types = {r.rule_type == 'recurring' for r in rules}
            if len(types) > 1:
                raise ValidationError('同一合同项不能混用周期性和阶段性收费。')
            for rule in rules:
                errors = validate_rule(rule, instance)
                if errors:
                    raise ValidationError('计价方式与现有规则不兼容：' + '；'.join(errors.values()))
    elif name == 'RevenueBillingRule':
        if not instance.contract_line_id:
            return
        line = instance.contract_line
        if instance.rule_type in STAGE_TYPES:
            if not instance.receivable_date:
                raise ValidationError({'receivable_date': '请填写应收日期。'})
        if old and old.receivable_lines.filter(status='active').exclude(bill__confirm_status='canceled').exists():
            if _changed(instance, old, (
                'receivable_date', 'amount_method', 'fixed_amount', 'milestone_percentage',
                'contract_line_id', 'contract_version_id', 'rule_type', 'payment_term_days',
                'valid_from', 'valid_to',
            )):
                raise ValidationError('规则已有有效应收，日期、金额及归属不可修改。')
        errors = validate_rule(instance, line)
        if (
            instance.contract_version_id
            and instance.contract_version_id != line.contract_version_id
        ):
            errors['contract_version'] = '计费规则版本必须与合同项版本一致。'
        if errors:
            raise ValidationError(errors)
        others = line.billing_rules.filter(is_active=True).exclude(pk=instance.pk)
        if (
            instance.is_active
            and others.exclude(rule_type='recurring').exists()
            and instance.rule_type == 'recurring'
        ):
            raise ValidationError('同一合同项不能混用周期性和阶段性收费。')
        if (
            instance.is_active
            and instance.rule_type in STAGE_TYPES
            and others.filter(rule_type='recurring').exists()
        ):
            raise ValidationError('同一合同项不能混用周期性和阶段性收费。')
    elif name == 'RevenueReceivableBill':
        engineering = old and old.lines.filter(contract_line__pricing_mode__in=('fixed', 'unit')).exists()
        if old and old.confirm_status != instance.confirm_status and not getattr(instance, '_review_authorized', False):
            raise ValidationError('请在核对账单页面执行状态变更。')
        if engineering and _changed(
            instance, old, ('contract_id', 'customer_id', 'billing_period', 'receivable_date', 'due_date')
        ):
            raise ValidationError('工程账单已包含应收事实，不能直接修改合同、客户或出账日期。')
        if engineering and instance.confirm_status != 'canceled':
            totals = old.lines.filter(status='active').aggregate(
                amount=Sum('amount'), sla_deduction=Sum('sla_deduction'), net_amount=Sum('net_amount')
            )
            if any(getattr(instance, key) != (total or ZERO) for key, total in totals.items()):
                raise ValidationError('工程账单金额必须与有效应收明细汇总一致。')
        if old and old.confirm_status == 'canceled' and instance.confirm_status != 'canceled':
            raise ValidationError('已作废账单不能恢复，请重新生成。')
    elif name == 'RevenueReceivableLine':
        if (
            old
            and _changed(instance, old, ('contract_line_id', 'billing_rule_id'))
        ):
            raise ValidationError('工程应收不可更换归属。')
        if not instance.contract_line_id:
            return
        line = instance.contract_line
        if old and _changed(
            instance,
            old,
            (
                'contract_line_id',
                'billing_rule_id',
                'idempotent_key',
                'status',
                'calculation_snapshot',
                'generation_paused',
                'start_date',
                'end_date',
            ),
        ):
            raise ValidationError('工程应收明细不可直接修改，请使用出账或账单作废流程。')
        if _changed(instance, old, ('bill_id', 'amount', 'receivable_date', 'due_date', 'review_history')):
            if (
                not getattr(instance, '_review_correction', False)
                or old.bill.confirm_status != 'draft'
                or instance.bill.confirm_status != 'draft'
                or instance.bill.contract_id != line.contract_id
            ):
                raise ValidationError('请在核对账单页面修正草稿明细。')
        if not old and instance.billing_rule.contract_line_id != line.pk:
            raise ValidationError('计费规则必须属于应收合同项。')
        if not old and instance.billing_rule.rule_type in STAGE_TYPES:
            available = stage_batches(line)
            batch = next((b for b in available if str(b.billing_rule_ids[0]) == str(instance.billing_rule_id)), None)
            if not batch or not batch.can_generate or batch.amount != instance.amount:
                raise ValidationError('应收金额或顺序与当前计算结果不一致，请刷新出账预览。')
            if instance.bill.contract_id != line.contract_id or instance.bill.confirm_status == 'canceled':
                raise ValidationError('应收必须属于同一合同的有效账单。')
            if instance.receivable_date != batch.receivable_date or instance.due_date != batch.due_date:
                raise ValidationError('应收日期或到期日期与节点计算结果不一致。')
            instance.calculation_snapshot = batch.calculation_basis
            if (
                instance.idempotent_key != batch.idempotent_key
                or instance.net_amount != instance.amount - instance.sla_deduction
            ):
                raise ValidationError('新应收的幂等键或净额与计算结果不一致。')


def contract_ids(instance):
    name = type(instance).__name__
    if name == 'RevenueContractLine':
        return [instance.contract_id]
    if name in ('RevenueBillingRule', 'RevenueReceivableLine'):
        return [instance.contract_line.contract_id] if instance.contract_line_id else []
    if name == 'RevenueReceivableBill':
        return [instance.contract_id]
    return []


@contextmanager
def locked_instance(instance):
    with transaction.atomic():
        ids = contract_ids(instance)
        old = _old(instance)
        if old:
            ids += contract_ids(old)
        list(models().RevenueContract.objects.select_for_update().filter(pk__in=ids).order_by('pk'))
        if type(instance).__name__ == 'RevenueReceivableLine' and instance.pk:
            models().RevenueReceivableLine.objects.select_for_update().get(pk=instance.pk)
        # Drop relation caches so a concurrent save cannot validate stale prices/rules.
        for name in ('contract_line', 'billing_rule', 'receivable_line', 'bill'):
            instance._state.fields_cache.pop(name, None)
        yield


def save_guarded(instance, save):
    with locked_instance(instance):
        validate_instance(instance)
        result = save()
        if type(instance).__name__ == 'RevenueReceivableLine':
            recompute_bill_totals(instance.bill_id, audit=getattr(instance, '_review_correction', False))
        return result


def line_summary(line):
    rows = list(_active_lines(line))
    confirmed = sum((r.net_amount for r in rows if r.bill.confirm_status == 'confirmed'), ZERO)
    draft = sum((r.net_amount for r in rows if r.bill.confirm_status == 'draft'), ZERO)
    pending = sum(
        (
            b.amount
            for b in stage_batches(line)
            if b.skip_reason_code != 'already_exists'
            and b.amount > ZERO
        ),
        ZERO,
    )
    return {
        'base_amount': line_amount(line),
        'confirmed_amount': confirmed,
        'draft_amount': draft,
        'pending_amount': pending,
        'remaining_amount': max(ZERO, line_amount(line) - sum((r.amount for r in rows), ZERO) - pending),
    }


def protect_deletion(sender, instance, **kwargs):
    """Also covers QuerySet/cascade deletions used by generic bulk delete views."""
    name = type(instance).__name__
    if name not in GUARDED_MODELS:
        return
    with locked_instance(instance):
        if (
            name == 'RevenueReceivableLine'

            and (instance.status == 'active' or instance.generation_paused or instance.review_history)
        ):
            raise ValidationError('有效工程应收不能删除，请先作废账单。')
