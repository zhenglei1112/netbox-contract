"""Pricing and engineering stage calculations, independent of Django/NetBox."""

from decimal import Decimal, ROUND_HALF_UP


ZERO = Decimal('0')
CENT = Decimal('0.01')
PRICING_CHOICES = (('fixed', '固定总价'), ('unit', '单价数量'))
AMOUNT_METHOD_CHOICES = (
    ('recurring', '周期单价数量'),
    ('fixed', '固定金额'),
    ('percentage', '本次比例'),
)
STAGE_TYPES = frozenset(('milestone', 'one_time'))


def value(obj, name, default=None):
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def money(amount):
    return Decimal(str(amount or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def line_amount(line):
    if value(line, 'pricing_mode', 'unit') == 'fixed':
        return money(value(line, 'agreed_amount'))
    return money(Decimal(str(value(line, 'unit_price') or 0)) * Decimal(str(value(line, 'quantity') or 0)))


def validate_pricing(line):
    mode = value(line, 'pricing_mode', 'unit')
    errors = {}
    if mode not in dict(PRICING_CHOICES):
        return {'pricing_mode': '无效的计价方式。'}
    if mode == 'fixed':
        if value(line, 'agreed_amount') is None or value(line, 'agreed_amount') <= 0:
            errors['agreed_amount'] = '固定总价必须大于零。'
        for name in ('unit_price', 'quantity', 'unit'):
            if value(line, name) not in (None, ''):
                errors[name] = '固定总价不使用单价、数量和单位，请清空该字段。'
    else:
        if value(line, 'unit_price') is None or value(line, 'unit_price') < 0:
            errors['unit_price'] = '单价必须大于或等于零。'
        if value(line, 'quantity') is None or value(line, 'quantity') <= 0:
            errors['quantity'] = '数量必须大于零。'
        if not value(line, 'unit'):
            errors['unit'] = '请填写计价单位。'
        if value(line, 'agreed_amount') is not None:
            errors['agreed_amount'] = '单价数量模式自动计算金额，请清空合同项金额。'
    return errors


def validate_rule(rule, line):
    errors = {}
    method = value(rule, 'amount_method', 'recurring')
    mode = value(line, 'pricing_mode', 'unit')
    stage = value(rule, 'rule_type') in STAGE_TYPES
    if method not in dict(AMOUNT_METHOD_CHOICES):
        errors['amount_method'] = '无效的金额算法。'
    if mode == 'fixed' and not stage:
        errors['rule_type'] = '固定总价合同项仅支持阶段性或一次性收费。'
    if not stage:
        if method != 'recurring':
            errors['amount_method'] = '周期性收费不使用阶段金额算法。'
        return errors
    if method not in ('fixed', 'percentage'):
        errors['amount_method'] = '阶段性和一次性规则仅支持固定金额或合同项比例。'
        return errors
    for name in ('unit_price', 'quantity'):
        if value(rule, name) is not None:
            errors[name] = '新阶段算法统一使用合同项金额，不支持规则单价或数量覆盖。'
    for name, applicable in (('fixed_amount', method == 'fixed'), ('milestone_percentage', method == 'percentage')):
        number = value(rule, name)
        if applicable and (number is None or number <= 0 or (name == 'milestone_percentage' and number > 100)):
            errors[name] = '请填写大于零的金额或 0～100 范围内的比例。'
        elif not applicable and number is not None:
            errors[name] = '所选金额算法不使用该字段。'
    cap = value(rule, 'total_cap_amount')
    if cap is not None and cap <= 0:
        errors['total_cap_amount'] = '规则限额必须大于零。'
    if (
        method == 'fixed'
        and value(rule, 'fixed_amount') is not None
        and value(rule, 'fixed_amount') > line_amount(line)
    ):
        errors['fixed_amount'] = '阶段金额不能超过合同项金额。'
    return errors


def active_receivable(row):
    return (
        value(row, 'status', 'active') == 'active'
        and value(value(row, 'bill'), 'confirm_status', 'confirmed') != 'canceled'
    )
