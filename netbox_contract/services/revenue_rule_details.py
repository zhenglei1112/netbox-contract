"""Build billing-rule details with fields appropriate to each rule type."""

from decimal import Decimal

from .revenue_pricing import line_amount, money, value
from .revenue_stage_dates import stage_amount


def build_rule_detail_sections(line, rules):
    sections = []
    for rule_type, label in (('recurring', '周期计费'), ('milestone', '阶段性付款'),
                             ('one_time', '一次性付款')):
        entries = []
        for rule in rules:
            if value(rule, 'rule_type') != rule_type:
                continue
            entry = {'rule': rule}
            if rule_type != 'recurring':
                method = value(rule, 'amount_method')
                base = line_amount(line)
                amount = percentage = None
                if method == 'percentage' and value(rule, 'milestone_percentage') is not None:
                    percentage = value(rule, 'milestone_percentage')
                    amount = stage_amount(rule, line)
                elif method == 'fixed' and value(rule, 'fixed_amount') is not None:
                    amount = stage_amount(rule, line)
                    if base > 0:
                        percentage = money(amount * Decimal('100') / base)
                entry.update(
                    payment_amount=amount, payment_percentage=percentage,
                    amount_is_calculated=method == 'percentage',
                    percentage_is_calculated=method == 'fixed',
                )
            entries.append(entry)
        if entries:
            sections.append({'label': label, 'is_recurring': rule_type == 'recurring',
                             'entries': entries})
    return sections
