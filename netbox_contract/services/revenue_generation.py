"""Pure receivable-generation and scheduling decisions for revenue billing rules.

This module is the single source of truth for:
- Future revenue forecasting (12 months + overdue unbilled history)
- Generation preview
- Formal receivable bill generation

It performs no ORM queries or writes directly, allowing deterministic testing.
"""

from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .revenue_pricing import active_receivable


ZERO = Decimal('0')
CENT = Decimal('0.01')
STAGE_RULE_TYPES = frozenset(('milestone', 'one_time'))


@dataclass
class ReceivableBatch:
    """Standardized receivable batch produced by calculation service."""
    idempotent_key: str
    contract_line_id: object
    contract_line: Any
    billing_rule_ids: Tuple[object, ...]
    rule: Any
    rule_type: str
    service_start: Optional[date]
    service_end: Optional[date]
    canonical_cycle_start: Optional[date]
    canonical_cycle_end: Optional[date]
    billing_period: str
    amount: Decimal
    receivable_date: Optional[date]
    due_date: Optional[date]
    schedule_state: str  # firm, estimated, pending_date, draft, confirmed
    can_generate: bool
    skip_reason_code: str
    skip_reason: str
    segments_data: List[Dict[str, Any]] = field(default_factory=list)
    calculation_basis: Dict[str, Any] = field(default_factory=dict)
    existing_line_id: Optional[object] = None

    @property
    def is_future(self) -> bool:
        """Indicates if the receivable date is missing or in the future."""
        if not self.receivable_date:
            return True
        return self.receivable_date > date.today()

    @property
    def is_billable(self) -> bool:
        """Compatible with views expecting is_billable."""
        return self.can_generate

    @property
    def status(self) -> str:
        """Compatible status representation for portfolio and detail views."""
        return self.schedule_state

    def to_preview_row(self) -> Dict[str, Any]:
        """Convert batch to dictionary row expected by UI templates."""
        return {
            'contract_line': self.contract_line,
            'rule': self.rule,
            'rule_type': self.rule_type,
            'period_start': self.canonical_cycle_start,
            'period_end': self.canonical_cycle_end,
            'active_start': self.service_start if self.can_generate else None,
            'active_end': self.service_end if self.can_generate else None,
            'billing_period': self.billing_period,
            'amount': self.amount,
            'idempotent_key': (
                self.idempotent_key if self.can_generate or self.skip_reason_code == 'already_exists' else ''
            ),
            'will_create': self.can_generate,
            'reason_code': self.skip_reason_code if not self.can_generate else 'ready',
            'reason': self.skip_reason if not self.can_generate else '可生成',
            'status_label': (
                '待生成' if self.can_generate else ('已存在' if self.skip_reason_code == 'already_exists' else '跳过')
            ),
            'receivable_date': self.receivable_date,
            'due_date': self.due_date,
            'batch': self,
            'calculation_basis': self.calculation_basis,
        }


def _value(item: Any, name: str, default: Any = None) -> Any:
    if item is None:
        return default
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _identity(item: Any) -> Any:
    if item is None:
        return None
    return _value(item, 'pk', _value(item, 'id'))


def _period_bounds(billing_period: str) -> Tuple[date, date]:
    try:
        year_text, month_text = str(billing_period).split('-', 1)
        year, month = int(year_text), int(month_text)
        if not (1 <= month <= 12):
            raise ValueError
        return date(year, month, 1), date(year, month, monthrange(year, month)[1])
    except (TypeError, ValueError):
        raise ValueError("billing_period must use YYYY-MM") from None


def _get_cycle_bounds(d: date, cycle: str) -> Tuple[date, date, str]:
    """Calculate canonical start, end, and period representation for a calendar cycle."""
    year = d.year
    month = d.month
    if cycle == 'quarter':
        q_idx = (month - 1) // 3
        start_m = q_idx * 3 + 1
        end_m = start_m + 2
        c_start = date(year, start_m, 1)
        c_end = date(year, end_m, monthrange(year, end_m)[1])
        b_period = f"{year:04d}-{end_m:02d}"
        return c_start, c_end, b_period
    elif cycle == 'year':
        c_start = date(year, 1, 1)
        c_end = date(year, 12, 31)
        b_period = f"{year:04d}-12"
        return c_start, c_end, b_period
    else:  # month
        c_start = date(year, month, 1)
        c_end = date(year, month, monthrange(year, month)[1])
        b_period = f"{year:04d}-{month:02d}"
        return c_start, c_end, b_period


def _add_months(value: date, months: int) -> date:
    target_index = value.year * 12 + value.month - 1 + months
    year, month_index = divmod(target_index, 12)
    month = month_index + 1
    return date(year, month, min(value.day, monthrange(year, month)[1]))


def _cycle_anchor(rule: Any, line: Any) -> date:
    return _value(rule, 'valid_from') or _value(line, 'valid_from')


def _rule_cycle_bounds(d: date, rule: Any, line: Any) -> Tuple[date, date, str]:
    """Resolve a containing cycle without letting short months move its anchor."""
    cycle = _value(rule, 'billing_cycle', 'month')
    if _value(rule, 'billing_cycle_mode', 'calendar') != 'anniversary':
        return _get_cycle_bounds(d, cycle)
    anchor = _cycle_anchor(rule, line)
    interval = {'month': 1, 'quarter': 3, 'year': 12}[cycle]
    months = (d.year - anchor.year) * 12 + d.month - anchor.month
    index = months // interval
    start = _add_months(anchor, index * interval)
    if start > d:
        index -= 1
        start = _add_months(anchor, index * interval)
    end = _add_months(anchor, (index + 1) * interval) - timedelta(days=1)
    return start, end, f'{start:%Y-%m}'


def _iter_rule_cycles(rule: Any, line: Any, first: date, last: date):
    """Enumerate complete cycles touching an inclusive date range."""
    current = first
    while current <= last:
        start, end, period = _rule_cycle_bounds(current, rule, line)
        yield period, start, end
        current = end + timedelta(days=1)


def _round_amount(amount: Decimal, precision: Any = '2') -> Decimal:
    prec_str = str(precision or '2')
    quantum = Decimal('1') if prec_str == '0' else Decimal(f"0.{'0' * (int(prec_str) - 1)}1")
    return amount.quantize(quantum)


def _resolve_rule_price(rule: Any, contract_line: Any) -> Tuple[Decimal, Decimal]:
    unit_price = _value(rule, 'unit_price')
    if unit_price is None:
        unit_price = _value(contract_line, 'unit_price', ZERO)
    quantity = _value(rule, 'quantity')
    if quantity is None:
        quantity = _value(contract_line, 'quantity', Decimal('1'))
    return Decimal(str(unit_price)), Decimal(str(quantity))


def _resolve_billing_dates(
    rule: Any,
    cycle_start: date,
    cycle_end: date,
    service_start: date,
) -> Tuple[date, date]:
    """Calculate receivable_date and due_date based on rule configuration."""
    direction = _value(rule, 'billing_direction', 'postpay')
    offset = _value(rule, 'billing_month_offset')
    if offset is None:
        offset = 0 if direction == 'prepay' else 1
    else:
        offset = int(offset)

    base_month_date = cycle_start if direction == 'prepay' else cycle_end
    target_month_date = _add_months(base_month_date, offset)
    year, month = target_month_date.year, target_month_date.month
    days_in_month = monthrange(year, month)[1]

    is_month_end = bool(_value(rule, 'is_month_end', False))
    gen_day = _value(rule, 'bill_generation_day')

    if is_month_end:
        calc_day = days_in_month
    elif gen_day is not None and int(gen_day) > 0:
        calc_day = min(int(gen_day), days_in_month)
    else:
        calc_day = days_in_month if direction == 'postpay' else 1

    receivable_date = date(year, month, calc_day)

    # First prepay period cannot be earlier than service start date
    if direction == 'prepay' and receivable_date < service_start:
        receivable_date = service_start

    term_days = int(_value(rule, 'payment_term_days', 30) or 30)
    due_date = receivable_date + timedelta(days=term_days)
    return receivable_date, due_date


def _recurring_segment_amount(
    unit_price: Decimal,
    quantity: Decimal,
    rule: Any,
    active_start: date,
    active_end: date,
    cycle_start: date,
    cycle_end: date,
) -> Decimal:
    base = unit_price * quantity
    proration = _value(rule, 'proration_rule', 'actual_days')
    if proration not in ('none', 'full_month'):
        total_days = Decimal((cycle_end - cycle_start).days + 1)
        active_days = Decimal((active_end - active_start).days + 1)
        base = base * active_days / total_days
    return _round_amount(base, _value(rule, 'rounding_precision', '2'))


def _resolve_stage_rule_total_cap(rule: Any, contract_line: Any) -> Decimal:
    """Resolve the total monetary cap for a milestone / one_time rule."""
    cap = _value(rule, 'total_cap_amount')
    if cap is not None and Decimal(str(cap)) > ZERO:
        return Decimal(str(cap))
    fixed = _value(rule, 'fixed_amount')
    if fixed is not None:
        return Decimal(str(fixed))
    pct = _value(rule, 'milestone_percentage')
    unit_price, quantity = _resolve_rule_price(rule, contract_line)
    base = unit_price * quantity
    if pct is not None and Decimal(str(pct)) > ZERO:
        return (base * Decimal(str(pct)) / Decimal('100')).quantize(CENT)
    return base.quantize(CENT)


def calculate_receivable_batches(
    contract_lines: Sequence[Any],
    billing_rules: Sequence[Any],
    *,
    existing_lines: Sequence[Any] = (),
    today: Optional[date] = None,
    scan_start: Optional[date] = None,
    scan_end: Optional[date] = None,
    billing_period: Optional[str] = None,
    receivable_start: Optional[date] = None,
    receivable_end: Optional[date] = None,
) -> List[ReceivableBatch]:
    """Single unified entry point producing ReceivableBatch instances.

    Handles recurring rules and single-date stage rules.
    """
    today = today or date.today()
    batches: List[ReceivableBatch] = []

    # Map existing lines by idempotent_key and track active/draft/confirmed status
    existing_by_key: Dict[str, Dict[str, Any]] = {}
    for el in existing_lines:
        if not active_receivable(el):
            continue
        key = _value(el, 'idempotent_key')
        if not key:
            continue
        status = _value(el, 'status', 'active')
        bill = _value(el, 'bill')
        bill_confirm = _value(bill, 'confirm_status', 'draft') if bill else 'draft'
        if status == 'active':
            existing_by_key[key] = {
                'line': el,
                'confirm_status': bill_confirm,
                'amount': _value(el, 'amount', ZERO),
            }

    # Group rules by contract_line_id
    lines_by_id = {_identity(line): line for line in contract_lines}
    rules_by_line: Dict[Any, List[Any]] = {}
    for rule in billing_rules:
        line_id = _value(rule, 'contract_line_id')
        if line_id in lines_by_id:
            rules_by_line.setdefault(line_id, []).append(rule)

    # -------------------------------------------------------------
    # 1. Process Recurring Rules per Contract Line
    # -------------------------------------------------------------
    for line_id, line in lines_by_id.items():
        line_start = _value(line, 'valid_from')
        line_end = _value(line, 'valid_to')
        line_rules = rules_by_line.get(line_id, [])
        recurring_rules = [
            r for r in line_rules
            if _value(r, 'rule_type') == 'recurring'
            and _value(r, 'is_active', True)
            and _value(r, 'status', 'effective') == 'effective'
        ]
        if not recurring_rules:
            continue

        periods_to_scan = set()
        for rule in recurring_rules:
            effective_start = max(line_start, _value(rule, 'valid_from') or line_start)
            effective_end = min(line_end or date.max, _value(rule, 'valid_to') or date.max)
            if effective_end < effective_start:
                continue
            if receivable_start is not None and receivable_end is not None:
                direction = _value(rule, 'billing_direction', 'postpay')
                offset = _value(rule, 'billing_month_offset')
                offset = int(offset) if offset is not None else (0 if direction == 'prepay' else 1)
                first = _add_months(receivable_start.replace(day=1), -offset)
                last_month = _add_months(receivable_end.replace(day=1), -offset)
                last = last_month.replace(day=monthrange(last_month.year, last_month.month)[1])
                # Both cycles touching a boundary month may have their endpoint there.
                periods_to_scan.update(_iter_rule_cycles(rule, line, first, last))
                if direction == 'prepay' and receivable_start <= effective_start <= receivable_end:
                    start, end, period = _rule_cycle_bounds(effective_start, rule, line)
                    periods_to_scan.add((period, start, end))
            elif billing_period:
                first, last = _period_bounds(billing_period)
                if _value(rule, 'billing_cycle_mode', 'calendar') == 'anniversary':
                    for period, start, end in _iter_rule_cycles(rule, line, first, last):
                        if first <= start <= last:
                            periods_to_scan.add((period, start, end))
                else:
                    start, end, period = _rule_cycle_bounds(first, rule, line)
                    periods_to_scan.add((period, start, end))
            else:
                first = max(scan_start or line_start, effective_start)
                last = min(scan_end or _add_months(today, 12), effective_end)
                periods_to_scan.update(_iter_rule_cycles(rule, line, first, last))

        for b_period, c_start, c_end in sorted(periods_to_scan):
            matching_segments = []
            rule_ids = set()

            for rule in recurring_rules:
                rule_bounds = _rule_cycle_bounds(c_start, rule, line)
                if rule_bounds[:2] != (c_start, c_end):
                    continue
                r_start = _value(rule, 'valid_from') or line_start
                r_end = _value(rule, 'valid_to') or line_end

                act_start = max(c_start, r_start)
                if line_start:
                    act_start = max(act_start, line_start)
                act_end = min(c_end, r_end) if r_end else c_end
                if line_end:
                    act_end = min(act_end, line_end)

                if act_start <= act_end:
                    u_price, qty = _resolve_rule_price(rule, line)
                    seg_amt = _recurring_segment_amount(
                        u_price, qty, rule, act_start, act_end, c_start, c_end
                    )
                    rule_id = _identity(rule)
                    rule_ids.add(rule_id)
                    matching_segments.append({
                        'rule': rule,
                        'rule_id': rule_id,
                        'segment_start': act_start,
                        'segment_end': act_end,
                        'start': act_start,
                        'end': act_end,
                        'unit_price': u_price,
                        'quantity': qty,
                        'amount': seg_amt,
                        'snapshot': {
                            'rule_type': 'recurring',
                            'billing_cycle': _value(rule, 'billing_cycle'),
                            'billing_cycle_mode': _value(rule, 'billing_cycle_mode', 'calendar'),
                            'cycle_anchor': _cycle_anchor(rule, line).isoformat(),
                            'billing_direction': _value(rule, 'billing_direction'),
                            'proration_rule': _value(rule, 'proration_rule'),
                            'rounding_precision': _value(rule, 'rounding_precision'),
                        },
                    })

            if not matching_segments:
                continue

            matching_segments.sort(key=lambda s: s['segment_start'])
            total_amount = sum((s['amount'] for s in matching_segments), ZERO)
            primary_segment = matching_segments[0]
            primary_rule = primary_segment['rule']
            actual_service_start = matching_segments[0]['segment_start']
            actual_service_end = matching_segments[-1]['segment_end']

            prepay_floor = actual_service_start
            if _value(primary_rule, 'billing_cycle_mode', 'calendar') == 'anniversary':
                prepay_floor = max(line_start, _value(primary_rule, 'valid_from') or line_start)
            rec_date, due_date = _resolve_billing_dates(
                primary_rule, c_start, c_end, prepay_floor
            )

            idempotent_key = (
                f"rec-line-{line_id}-cycle-{c_start:%Y%m%d}-{c_end:%Y%m%d}"
            )

            existing_info = existing_by_key.get(idempotent_key)
            existing_line_id = None
            if existing_info:
                existing_line_id = _identity(existing_info['line'])
                confirm_status = existing_info['confirm_status']
                schedule_state = 'confirmed' if confirm_status == 'confirmed' else 'draft'
                can_generate = False
                skip_code = 'already_exists'
                skip_reason = '已生成应收明细，不重复生成'
            else:
                schedule_state = 'firm'
                if rec_date > today:
                    can_generate = False
                    skip_code = 'not_due'
                    skip_reason = f'未到出账日期 ({rec_date})'
                else:
                    can_generate = True
                    skip_code = ''
                    skip_reason = '可出账'

            batches.append(ReceivableBatch(
                idempotent_key=idempotent_key,
                contract_line_id=line_id,
                contract_line=line,
                billing_rule_ids=tuple(sorted(rule_ids)),
                rule=primary_rule,
                rule_type='recurring',
                service_start=actual_service_start,
                service_end=actual_service_end,
                canonical_cycle_start=c_start,
                canonical_cycle_end=c_end,
                billing_period=b_period,
                amount=total_amount,
                receivable_date=rec_date,
                due_date=due_date,
                schedule_state=schedule_state,
                can_generate=can_generate,
                skip_reason_code=skip_code,
                skip_reason=skip_reason,
                segments_data=matching_segments,
                calculation_basis={
                    'billing_cycle_mode': _value(primary_rule, 'billing_cycle_mode', 'calendar'),
                    'cycle_anchor': _cycle_anchor(primary_rule, line).isoformat(),
                    'cycle_start': c_start,
                    'cycle_end': c_end,
                    'segments_count': len(matching_segments),
                },
                existing_line_id=existing_line_id,
            ))

    # -------------------------------------------------------------
    # 2. Process Stage Rules (Milestone & One_Time) per Rule
    # -------------------------------------------------------------
    from .revenue_stage_dates import calculate_date_batches
    for line_id, line in lines_by_id.items():
        if _value(line, 'status', 'active') != 'active':
            continue
        batches.extend(calculate_date_batches(
            line, rules_by_line.get(line_id, []), existing_lines,
            today=today, billing_period=billing_period,
        ))

    if receivable_start is not None and receivable_end is not None:
        batches = [
            batch for batch in batches
            if batch.receivable_date is None or receivable_start <= batch.receivable_date <= receivable_end
        ]
    paused = {_value(row, 'idempotent_key') for row in existing_lines if _value(row, 'generation_paused', False)}
    for batch in batches:
        if batch.idempotent_key in paused and batch.skip_reason_code != 'already_exists':
            batch.can_generate = False
            batch.skip_reason_code = 'paused'
            batch.skip_reason = '已作废，等待人工重新出账'
    return batches


def build_receivable_generation_preview(
    contract_lines: Sequence[Any],
    billing_rules: Sequence[Any],
    billing_period: str,
    *,
    existing_idempotent_keys: Sequence[str] = (),
    existing_lines: Optional[Sequence[Any]] = None,
) -> Dict[str, Any]:
    """Compatibility interface producing standard preview output for views & tests."""
    period_start, period_end = _period_bounds(billing_period)
    existing_mock_lines = [
        {'idempotent_key': k, 'status': 'active', 'bill': {'confirm_status': 'confirmed'}}
        for k in existing_idempotent_keys
    ]

    batches = calculate_receivable_batches(
        contract_lines,
        billing_rules,
        existing_lines=existing_lines if existing_lines is not None else existing_mock_lines,
        billing_period=billing_period,
    )

    rows = [b.to_preview_row() for b in batches]
    ready_rows = [r for r in rows if r['will_create']]

    return {
        'billing_period': billing_period,
        'period_start': period_start,
        'period_end': period_end,
        'rows': rows,
        'create_count': len(ready_rows),
        'skip_count': len(rows) - len(ready_rows),
        'create_total': sum((r['amount'] for r in ready_rows), ZERO),
        'batches': batches,
    }
