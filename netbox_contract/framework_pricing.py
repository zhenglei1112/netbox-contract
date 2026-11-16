"""Versioned framework maintenance price schedules (no payment side effects)."""

from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError


PROFILE_CHOICES = (('auto', '按分类名称识别'), ('framework', '框架代维'), ('disabled', '不启用'))
METHODS = {'fixed': '固定单价', 'tiered': '按规格分档', 'duration': '首班次及超时'}
UNITS = {'fault': '次（故障）', 'shift': '班次', 'device': '台', 'km': '公里', 'piece': '个'}


def pricing_profile(contract_type):
    if contract_type is None:
        return 'disabled'
    configured = getattr(contract_type, 'maintenance_pricing_mode', 'auto')
    if configured != 'auto':
        return configured
    name = contract_type.name
    enabled = name == '代维-日常' or ('框架' in name and ('代维' in name or '维护' in name))
    return 'framework' if enabled else 'disabled'


def empty_schedule():
    names = [
        ('A1', '纤芯改跳', 'fault', 'fixed'),
        ('A2', '纤芯直熔', 'fault', 'fixed'),
        ('A3', '临时代通或在用光缆修复', 'fault', 'tiered'),
        ('A4', '临时代通且在用光缆修复', 'fault', 'tiered'),
        ('B1', '施工盯防', 'shift', 'fixed'),
        ('B2', '割接盯防', 'shift', 'fixed'),
        ('C1', '空调室外机清洁', 'device', 'fixed'),
        ('D1', '光缆及沿线机房巡检', 'km', 'fixed'),
        ('E1', '10kW以下油机发电', 'shift', 'duration'),
        ('E2', '30kW-100kW油机发电', 'shift', 'duration'),
        ('E3', '100kW-150kW油机发电', 'shift', 'duration'),
    ]
    services = []
    for code, name, unit, method in names:
        services.append(
            dict(
                code=code,
                name=name,
                unit=unit,
                method=method,
                unit_price=None,
                tiers=[],
                tier_basis='max_cores' if code == 'A4' else 'cores',
                boundaries_confirmed=False,
                base_hours=None,
                base_price=None,
                overtime_price=None,
                overtime_rounding='pending',
                notes='',
                source='',
            )
        )
    return dict(
        schema_version=1,
        kind='framework',
        currency='CNY',
        price_basis='unknown',
        service_tax_rate=None,
        material_tax_rate=None,
        effective=dict(start_date=None, end_date=None, start_basis='首份服务结算单的服务日期（按合同核实）'),
        settlement=dict(cycle='quarterly', quantity_basis='甲方审定工作量'),
        services=services,
        materials=[
            dict(code=code, name=name, specification=specification, unit=unit, unit_price=None)
            for code, name, specification, unit in (
                ('M01', '光缆', 'GYTA-48B1.3 48芯', 'km'),
                ('M02', '光缆', 'GYTA-96B1.3 96芯', 'km'),
                ('M03', '光缆', 'GYTA-144B1.3 144芯', 'km'),
                ('M04', '光缆', 'GYTA-288B1.3 288芯', 'km'),
                ('M05', '接头盒', '48芯', 'piece'),
                ('M06', '接头盒', '96芯', 'piece'),
                ('M07', '接头盒', '144芯', 'piece'),
                ('M08', '接头盒', '288芯', 'piece'),
            )
        ],
        notes='',
    )


def normalize_framework_pricing(value):
    """Discard the retired item status key from legacy schedules without changing prices."""
    if not isinstance(value, dict):
        return value
    result = dict(value)
    for group in ('services', 'materials'):
        items = value.get(group)
        if isinstance(items, list):
            result[group] = [
                {key: field for key, field in item.items() if key != 'status'} if isinstance(item, dict) else item
                for item in items
            ]
    return result


def validate_framework_pricing(value):
    """Reject ambiguous structure, nonfinite numbers and overlapping confirmed tiers."""

    value = normalize_framework_pricing(value)

    def fail(message):
        raise ValidationError(message)

    def keys(obj, allowed, label):
        if not isinstance(obj, dict):
            fail(f'{label}必须为JSON对象。')
        extra = set(obj) - set(allowed)
        if extra:
            fail(f'{label}存在不支持的字段：{", ".join(sorted(extra))}')

    def text(obj, name, label, required=False):
        v = obj.get(name, '')
        if not isinstance(v, str) or len(v) > 4000 or (required and not v.strip()):
            fail(f'{label}格式不正确或未填写。')

    def number(v, label, required=False, positive=False, maximum=None):
        if v is None:
            if required:
                fail(f'{label}不能为空。')
            return None
        if not isinstance(v, str) or len(v) > 32:
            fail(f'{label}须使用十进制字符串。')
        try:
            n = Decimal(v)
        except InvalidOperation:
            fail(f'{label}不是有效数值。')
        if not n.is_finite() or n < 0 or (positive and n == 0) or n > Decimal('999999999999'):
            fail(f'{label}须为有限的非负数。')
        if n.as_tuple().exponent < -6:
            fail(f'{label}最多保留6位小数。')
        if maximum is not None and n > maximum:
            fail(f'{label}超出允许范围。')
        return n

    if value == {}:
        return
    template = empty_schedule()
    keys(value, template, '收费标准')
    if type(value.get('schema_version')) is not int or value['schema_version'] != 1 or value.get('kind') != 'framework':
        fail('仅支持schema_version=1的框架代维收费标准。')
    if value.get('currency') != 'CNY' or value.get('price_basis') not in ('unknown', 'inclusive', 'exclusive'):
        fail('币种或含税口径不正确。')
    for field in ('service_tax_rate', 'material_tax_rate'):
        number(value.get(field), '税率', maximum=Decimal(1))
    text(value, 'notes', '补充说明')
    effective = value.get('effective')
    keys(effective, template['effective'], '生效范围')
    dates = []
    for field in ('start_date', 'end_date'):
        v = effective.get(field)
        try:
            parsed = date.fromisoformat(v) if isinstance(v, str) and len(v) == 10 else None
        except ValueError:
            parsed = None
        if v is not None and parsed is None:
            fail('生效日期应为YYYY-MM-DD或null。')
        dates.append(parsed)
    if all(dates) and dates[0] > dates[1]:
        fail('结束日期不得早于起始日期。')
    text(effective, 'start_basis', '起算依据')
    settlement = value.get('settlement')
    keys(settlement, template['settlement'], '结算规则')
    if settlement.get('cycle') not in ('monthly', 'quarterly', 'yearly', 'per_order', 'other'):
        fail('结算周期不正确。')
    text(settlement, 'quantity_basis', '工作量确认依据')
    for group in ('services', 'materials'):
        items = value.get(group)
        if not isinstance(items, list) or len(items) > 200:
            fail('服务和材料清单必须为数组，且各不超过200项。')
        seen = set()
        for item in items:
            allowed = (
                template['services'][0]
                if group == 'services'
                else dict.fromkeys(('code', 'name', 'specification', 'unit', 'unit_price', 'notes', 'source'))
            )
            keys(item, allowed, '收费项目')
            for field in ('code', 'name', 'unit'):
                text(item, field, field, required=True)
            code = item['code'].strip().casefold()
            if code in seen:
                fail(f'项目编码重复：{item["code"]}')
            seen.add(code)
            for field in ('notes', 'source'):
                text(item, field, field)
            if item.get('unit') not in UNITS:
                fail('项目单位不正确。')
            if group == 'materials':
                text(item, 'specification', '材料规格')
                number(item.get('unit_price'), '材料单价')
                continue
            method = item.get('method')
            if method not in METHODS:
                fail('不支持的计费方式。')
            if type(item.get('boundaries_confirmed')) is not bool:
                fail('档位边界确认状态必须为布尔值。')
            if item.get('tier_basis') not in ('cores', 'max_cores', 'specification'):
                fail('分档依据不正确。')
            if item.get('overtime_rounding') not in ('pending', 'pro_rata', 'ceil_hour'):
                fail('超时时间进位规则不正确。')
            duration_fields = ('base_hours', 'base_price', 'overtime_price')
            duration_started = method == 'duration' and any(item.get(field) is not None for field in duration_fields)
            for field in ('unit_price', *duration_fields):
                number(item.get(field), field, required=duration_started and field in duration_fields,
                       positive=(field == 'base_hours'))
                active = (method == 'fixed' and field == 'unit_price') or (method == 'duration' and field in duration_fields)
                if item.get(field) is not None and not active:
                    fail('计费方式与已填写金额不一致，请清空不适用金额。')
            tiers = item.get('tiers')
            if not isinstance(tiers, list) or len(tiers) > 100 or (method != 'tiered' and tiers):
                fail('档位清单格式或计费方式不正确。')
            intervals = []
            for tier in tiers:
                keys(tier, ('label', 'min', 'max', 'min_inclusive', 'max_inclusive', 'unit_price'), '档位')
                text(tier, 'label', '档位名称', required=True)
                number(tier.get('unit_price'), '档位单价')
                low = number(tier.get('min'), '档位下限')
                high = number(tier.get('max'), '档位上限')
                for field in ('min_inclusive', 'max_inclusive'):
                    if type(tier.get(field)) is not bool:
                        fail('档位开闭边界须为布尔值。')
                if (
                    low is not None
                    and high is not None
                    and (low > high or (low == high and not (tier['min_inclusive'] and tier['max_inclusive'])))
                ):
                    fail('档位上下限不正确。')
                intervals.append((low or Decimal(0), high, tier['min_inclusive'], tier['max_inclusive']))
            if item['boundaries_confirmed'] and method == 'tiered':
                if not tiers or any(t.get('min') is None for t in tiers):
                    fail('已确认档位须填写每档下限；无上限可留空。')
                intervals.sort(key=lambda x: x[0])
                for a, b in zip(intervals, intervals[1:]):
                    if a[1] is None or a[1] > b[0] or (a[1] == b[0] and a[3] and b[2]):
                        fail('已确认档位存在重叠边界。')


def validate_contract_pricing(value, contract_type):
    value = normalize_framework_pricing(value)
    validate_framework_pricing(value)
    if value and pricing_profile(contract_type) != 'framework':
        raise ValidationError('当前合同分类未启用框架代维收费标准，请先调整分类或清空收费标准。')
    return value
