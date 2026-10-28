from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from .revenue_generation import calculate_receivable_batches


ZERO = Decimal('0')
FILTER_KEYS = frozenset({'all', 'attention', 'overdue', 'next_30_days', 'next_90_days', 'pending_date'})


def _amount(value):
    return value if value is not None else ZERO


def _value(item, name, default=None):
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _identity(item):
    if item is None:
        return None
    return _value(item, 'pk', _value(item, 'id'))


def _add_months(value, months):
    index = value.year * 12 + value.month - 1 + months
    year, month_index = divmod(index, 12)
    month = month_index + 1
    return date(year, month, min(value.day, monthrange(year, month)[1]))


def _month_day(year, month, day):
    return date(year, month, min(max(int(day or 1), 1), monthrange(year, month)[1]))


def _rounded_amount(line, rule, active_start=None, active_end=None, period_start=None, period_end=None):
    amount = Decimal(str(_value(line, 'unit_price', ZERO))) * Decimal(str(_value(line, 'quantity', ZERO)))
    if (
        active_start is not None
        and active_end is not None
        and period_start is not None
        and period_end is not None
        and _value(rule, 'proration_rule', 'none') not in {'none', 'full_month'}
    ):
        amount *= Decimal((active_end - active_start).days + 1) / Decimal((period_end - period_start).days + 1)
    precision = str(_value(rule, 'rounding_precision', '2') or '2')
    quantum = Decimal('1') if precision == '0' else Decimal(f'0.{"0" * (int(precision) - 1)}1')
    return amount.quantize(quantum)


def _event_identity(event):
    event_key = event.get('event_key')
    if event_key:
        return ('event_key', event_key)
    line = event.get('line')
    line_pk = getattr(line, 'pk', None)
    if line_pk is not None:
        return ('line_pk', line_pk)
    return ('object', id(event))


def _charge_item(contract_line):
    value = getattr(contract_line, 'charge_item', None)
    if value not in (None, ''):
        return value
    return ''


def _formed_node(event):
    contract_line = event.get('contract_line')
    receivable_amount = _amount(event.get('net_amount'))
    invoiced_amount = _amount(event.get('mapped_amount'))
    received_amount = _amount(event.get('receipted_amount'))
    unreceived_amount = _amount(event.get('unreceived_amount', receivable_amount - received_amount))
    actual_receivable_date = event.get('receivable_date')
    due_date = event.get('due_date')
    return {
        'node_key': event.get('event_key') or event.get('event_dom_id') or _event_identity(event),
        'kind': 'formed',
        'kind_label': '已形成应收',
        'date_certainty': 'actual',
        'timeline_date': due_date or actual_receivable_date,
        'contract_line': contract_line,
        'contract_line_url': event.get('contract_line_url') or '',
        'charge_item': _charge_item(contract_line),
        'billing_rule': event.get('billing_rule'),
        'actual_receivable_date': actual_receivable_date,
        'due_date': due_date,
        'receivable_amount': receivable_amount,
        'invoiced_amount': invoiced_amount,
        'received_amount': received_amount,
        'unreceived_amount': unreceived_amount,
        'status': event.get('collection_status') or 'receivable',
        'status_label': event.get('collection_status_label') or '已形成应收',
        'risk_level': event.get('risk_level') or 'muted',
        'event_key': event.get('event_key') or '',
        'event_dom_id': event.get('event_dom_id') or '',
    }


def _rule_projection_node(
    line,
    rule,
    *,
    billing_period,
    timeline_date,
    amount,
    date_certainty='fixed',
    status='planned',
    risk_level='muted',
):
    rule_id = _identity(rule)
    line_id = _identity(line)
    status_label = {
        'planned': '待形成',
        'missing_receivable_date': '待补日期',
        'receivable_outside_validity': '应收日期超出有效期',
        'invalid_stage_amount': '阶段金额待补充',
        'not_due': '未到出账日期',
        'stage_cap_exceeded': '阶段额度超限',
        'invalid_stage_batch': '存在未解决的阶段错误',
        'invalid_stage_fields': '阶段字段配置有误',
    }.get(status, status)
    return {
        'node_key': f'billing-rule:{rule_id}:{billing_period}',
        'kind': 'planned',
        'kind_label': '规则预测',
        'date_certainty': date_certainty,
        'timeline_date': timeline_date,
        'contract_line': line,
        'contract_line_url': _value(line, 'get_absolute_url', lambda: '')()
        if callable(_value(line, 'get_absolute_url'))
        else '',
        'charge_item': _value(line, 'charge_item', ''),
        'billing_rule': rule,
        'billing_period': billing_period,
        'plan': None,
        'plan_url': '',
        'original_version': None,
        'original_version_url': '',
        'original_plan_date': None,
        'original_plan_amount': ZERO,
        'current_version': None,
        'current_version_url': '',
        'current_plan_date': timeline_date,
        'current_plan_amount': amount,
        'actual_receivable_date': None,
        'due_date': timeline_date,
        'receivable_amount': ZERO,
        'invoiced_amount': ZERO,
        'received_amount': ZERO,
        'unreceived_amount': ZERO,
        'status': status,
        'status_label': status_label,
        'risk_level': risk_level,
        'event_key': '',
        'event_dom_id': '',
        'contract_line_id': line_id,
    }


def build_rule_projection_nodes(
    contract_lines,
    billing_rules,
    event_rows=(),
    *,
    today=None,
    projection_end=None,
):
    """Project effective billing rules without requiring receivable plans.

    Confirmed recurring facts suppress the same ``(rule, billing_period)``
    projection.  For stage rules any confirmed fact for the rule wins over a
    projection. Stage dates and amounts come from the generation decision engine.
    A recurring node's timeline date is its configured bill-generation date;
    the active period end remains an amount-calculation boundary, not the node date.
    """
    today = today or date.today()
    projection_end = projection_end or today + timedelta(days=365)
    if projection_end < today:
        return []
    lines_by_id = {_identity(line): line for line in contract_lines}
    confirmed_periods = set()
    confirmed_cycle_keys = set()
    confirmed_service_periods = set()
    formed_stage_rules = set()
    for event in event_rows:
        if not _value(event, 'is_confirmed', False):
            continue
        event_rule = _value(event, 'billing_rule')
        rule_id = _value(event, 'billing_rule_id', _identity(event_rule))
        if rule_id is None:
            continue
        event_line = _value(event, 'line')
        cycle_key = _value(event_line, 'idempotent_key')
        if cycle_key:
            confirmed_cycle_keys.add(cycle_key)
        else:
            service_period = _value(event_line, 'canonical_period') or _value(event, 'billing_period')
            if service_period:
                confirmed_service_periods.add((str(rule_id), str(service_period)))
        period = _value(event, 'billing_period')
        if period:
            confirmed_periods.add((str(rule_id), str(period)))
        formed_stage_rules.add(str(rule_id))

    nodes = []
    for rule in billing_rules:
        if not _value(rule, 'is_active', True) or _value(rule, 'status', 'effective') != 'effective':
            continue
        rule_id = _identity(rule)
        line = lines_by_id.get(_value(rule, 'contract_line_id')) or _value(rule, 'contract_line')
        if line is None or _value(line, 'status', 'active') != 'active':
            continue
        line_start = _value(line, 'valid_from')
        line_end = _value(line, 'valid_to')
        if not isinstance(line_start, date):
            continue
        rule_type = _value(rule, 'rule_type')
        if rule_type == 'recurring':
            if _value(rule, 'billing_cycle_mode', 'calendar') == 'anniversary':
                batches = calculate_receivable_batches(
                    [line], [rule], today=today, receivable_start=today, receivable_end=projection_end,
                )
                for batch in batches:
                    # Several cycles can be billed in one month. Match their full
                    # identity, using service periods only for older facts without keys.
                    if (batch.idempotent_key in confirmed_cycle_keys
                            or (str(rule_id), batch.billing_period) in confirmed_service_periods):
                        continue
                    nodes.append(_rule_projection_node(
                        line, rule, billing_period=batch.billing_period,
                        timeline_date=batch.receivable_date, amount=batch.amount,
                    ))
                continue
            interval = {'month': 1, 'quarter': 3, 'year': 12}.get(_value(rule, 'billing_cycle'), 1)
            period_start = date(line_start.year, line_start.month, 1)
            while period_start <= projection_end and (line_end is None or period_start <= line_end):
                period_end = _add_months(period_start, interval) - timedelta(days=1)
                active_start = max(period_start, line_start)
                active_end = min(period_end, line_end) if line_end else period_end
                billing_period = f'{period_start:%Y-%m}'
                direction_month = period_start if _value(rule, 'billing_direction') == 'prepay' else period_end
                billing_date = _month_day(
                    direction_month.year, direction_month.month, _value(rule, 'bill_generation_day', 1)
                )
                if (
                    active_start <= active_end
                    and today <= billing_date <= projection_end
                    and (str(rule_id), billing_period) not in confirmed_periods
                ):
                    nodes.append(
                        _rule_projection_node(
                            line,
                            rule,
                            billing_period=billing_period,
                            timeline_date=billing_date,
                            amount=_rounded_amount(line, rule, active_start, active_end, period_start, period_end),
                        )
                    )
                period_start = _add_months(period_start, interval)
            continue

    # All stage projections use the same date/amount decision engine as generation.
    engineering_lines = list(contract_lines)
    engineering_batches = calculate_receivable_batches(
        engineering_lines, billing_rules,
        existing_lines=[_value(event, 'line') for event in event_rows if _value(event, 'line')],
        today=today, scan_end=projection_end,
    )
    for batch in engineering_batches:
        if (batch.rule_type == 'recurring' or batch.skip_reason_code == 'already_exists'
                or str(_identity(batch.rule)) in formed_stage_rules):
            continue
        if batch.receivable_date and batch.receivable_date > projection_end:
            continue
        node = _rule_projection_node(
            batch.contract_line, batch.rule, billing_period=batch.billing_period,
            timeline_date=batch.receivable_date, amount=batch.amount,
            date_certainty='pending_date' if batch.receivable_date is None else (
                'estimated' if batch.schedule_state == 'estimated' else 'fixed'),
            status=batch.skip_reason_code or 'planned',
            risk_level='warning' if batch.skip_reason_code in (
                'stage_cap_exceeded', 'negative_stage_delta', 'invalid_stage_batch') else 'muted',
        )
        node['node_key'] = batch.idempotent_key
        nodes.append(node)
    return nodes


def _matches_filter(node, filter_key, today):
    if filter_key == 'all':
        return True
    if filter_key == 'pending_date':
        return node['date_certainty'] == 'pending_date'
    if filter_key == 'attention':
        return (
            _matches_filter(node, 'overdue', today)
            or _matches_filter(node, 'pending_date', today)
            or _matches_filter(node, 'next_30_days', today)
        )

    timeline_date = node['timeline_date']
    if timeline_date is None:
        return False
    if filter_key == 'overdue':
        due_date = node['due_date']
        return (
            node['kind'] == 'formed' and due_date is not None and due_date < today and node['unreceived_amount'] > ZERO
        )

    days = (timeline_date - today).days
    if filter_key == 'next_30_days':
        return 0 <= days <= 30
    return 0 <= days <= 90


def _sort_key(node):
    kind_order = 0 if node['kind'] == 'formed' else 1
    return (node['timeline_date'] or date.max, kind_order, str(node['node_key']))


def build_revenue_timeline(
    event_rows,
    *,
    today=None,
    filter_key='all',
    contract_lines=(),
    billing_rules=(),
    projection_end=None,
):
    """Project receivable facts and billing rules into one chronological view.

    Formed receivables suppress the corresponding rule forecast.
    """
    if filter_key not in FILTER_KEYS:
        raise ValueError(f'Unsupported timeline filter: {filter_key}')
    today = today or date.today()
    event_rows = list(event_rows)
    nodes = [_formed_node(event) for event in event_rows if event.get('is_confirmed')]
    rule_nodes = build_rule_projection_nodes(
        contract_lines,
        billing_rules,
        event_rows,
        today=today,
        projection_end=projection_end,
    )
    nodes.extend(rule_nodes)
    nodes.sort(key=_sort_key)
    filtered_nodes = [node for node in nodes if _matches_filter(node, filter_key, today)]
    counts = {key: sum(1 for node in nodes if _matches_filter(node, key, today)) for key in FILTER_KEYS}
    return {
        'nodes': filtered_nodes,
        'all_nodes': nodes,
        'active_filter': filter_key,
        'filter_counts': counts,
        'has_data': bool(nodes),
        'visible_totals': {
            'node_count': len(filtered_nodes),
            'receivable_amount': sum((node['receivable_amount'] for node in filtered_nodes), ZERO),
            'invoiced_amount': sum((node['invoiced_amount'] for node in filtered_nodes), ZERO),
            'received_amount': sum((node['received_amount'] for node in filtered_nodes), ZERO),
            'unreceived_amount': sum((node['unreceived_amount'] for node in filtered_nodes), ZERO),
            'planned_amount': sum(
                (node['current_plan_amount'] for node in filtered_nodes if node['kind'] == 'planned'),
                ZERO,
            ),
        },
        'totals': {
            'node_count': len(nodes),
            'formed_count': sum(1 for node in nodes if node['kind'] == 'formed'),
            'planned_count': sum(1 for node in nodes if node['kind'] == 'planned'),
            'pending_date_count': counts['pending_date'],
            'risk_count': sum(1 for node in nodes if node['risk_level'] in {'warning', 'danger'}),
            'receivable_amount': sum((node['receivable_amount'] for node in nodes), ZERO),
            'invoiced_amount': sum((node['invoiced_amount'] for node in nodes), ZERO),
            'received_amount': sum((node['received_amount'] for node in nodes), ZERO),
            'unreceived_amount': sum((node['unreceived_amount'] for node in nodes), ZERO),
            'planned_amount': sum(
                (node['current_plan_amount'] for node in nodes if node['kind'] == 'planned'),
                ZERO,
            ),
        },
    }
