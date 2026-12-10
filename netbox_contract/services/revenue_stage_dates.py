"""One billing rule, one date and one amount. No event dependencies."""

from datetime import timedelta
from decimal import Decimal

from .revenue_pricing import active_receivable, line_amount, money, validate_rule, value

STAGE_TYPES = ('milestone', 'one_time')


def stage_amount(rule, line):
    method = value(rule, 'amount_method')
    if method == 'fixed':
        return money(value(rule, 'fixed_amount'))
    if method == 'percentage':
        base = line_amount(line)
        return money(base * Decimal(str(value(rule, 'milestone_percentage') or 0)) / 100)
    return money(0)


def calculate_date_batches(line, rules, existing, *, today, billing_period=None):
    from .revenue_generation import ReceivableBatch

    results = []
    line_id = value(line, 'pk', value(line, 'id'))
    for rule in rules:
        if (value(rule, 'rule_type') not in STAGE_TYPES or not value(rule, 'is_active', True)
                or value(rule, 'status', 'effective') != 'effective'):
            continue
        rule_id = value(rule, 'pk', value(rule, 'id'))
        key = f'stage-line-{line_id}-rule-{rule_id}-dated'
        rec_date = value(rule, 'receivable_date')
        amount = stage_amount(rule, line)
        old = next((r for r in existing if active_receivable(r) and (
            value(r, 'idempotent_key') == key or (
                str(value(r, 'billing_rule_id')) == str(rule_id)
                and str(value(r, 'contract_line_id')) == str(line_id)))), None)
        state, code, reason = 'firm', '', '可生成'
        if old is not None:
            state = 'confirmed' if value(value(old, 'bill'), 'confirm_status') == 'confirmed' else 'draft'
            code, reason = 'already_exists', '已生成应收明细，不重复生成'
            rec_date = value(old, 'receivable_date', rec_date)
            amount = money(value(old, 'amount', amount))
        elif not rec_date:
            state, code, reason = 'pending_date', 'missing_receivable_date', '待补日期'
        elif amount <= 0 or validate_rule(rule, line):
            code, reason = 'invalid_stage_amount', '请填写有效的阶段金额或比例'
        else:
            start = max(d for d in (value(line, 'valid_from'), value(rule, 'valid_from')) if d) if (
                value(line, 'valid_from') or value(rule, 'valid_from')) else None
            ends = [d for d in (value(line, 'valid_to'), value(rule, 'valid_to')) if d]
            if (start and rec_date < start) or (ends and rec_date > min(ends)):
                code, reason = 'receivable_outside_validity', '应收日期不在合同项或规则有效期内'
            elif billing_period and f'{rec_date:%Y-%m}' != billing_period:
                code, reason = 'receivable_outside_period', '应收日期不在当前账期'
            elif rec_date > today:
                code, reason = 'not_due', f'未到应收日期 ({rec_date})'
        term = value(rule, 'payment_term_days', 30)
        due_date = rec_date + timedelta(days=30 if term is None else int(term)) if rec_date else None
        if old is not None:
            due_date = value(old, 'due_date', due_date)
        basis = {'rule_type': value(rule, 'rule_type'), 'amount_method': value(rule, 'amount_method'),
                 'receivable_date': rec_date.isoformat() if rec_date else None, 'amount': str(amount)}
        results.append(ReceivableBatch(
            idempotent_key=key, contract_line_id=line_id, contract_line=line,
            billing_rule_ids=(rule_id,), rule=rule, rule_type=value(rule, 'rule_type'),
            service_start=rec_date, service_end=rec_date,
            canonical_cycle_start=rec_date, canonical_cycle_end=rec_date,
            billing_period=f'{rec_date:%Y-%m}' if rec_date else '', amount=amount,
            receivable_date=rec_date, due_date=due_date, schedule_state=state,
            can_generate=not code, skip_reason_code=code, skip_reason=reason,
            calculation_basis=basis,
            segments_data=[{'rule': rule, 'rule_id': rule_id, 'segment_start': rec_date or today,
                            'segment_end': rec_date or today, 'unit_price': amount,
                            'quantity': Decimal('1'), 'amount': amount, 'snapshot': basis}],
            existing_line_id=value(old, 'pk', value(old, 'id')) if old is not None else None,
        ))
    billed = sum((money(value(r, 'amount')) for r in existing
                  if active_receivable(r) and str(value(r, 'contract_line_id')) == str(line_id)), Decimal('0'))
    planned = sum((b.amount for b in results if b.skip_reason_code != 'already_exists'), Decimal('0'))
    if billed + planned > line_amount(line):
        for batch in results:
            if batch.skip_reason_code != 'already_exists':
                batch.can_generate = False
                batch.skip_reason_code = 'stage_cap_exceeded'
                batch.skip_reason = '阶段计划与已有应收合计超过合同项金额'
    return results
