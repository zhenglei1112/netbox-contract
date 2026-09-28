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


ZERO = Decimal('0')
CENT = Decimal('0.01')
STAGE_RULE_TYPES = frozenset(('milestone', 'one_time'))


@dataclass(frozen=True)
class TriggerFact:
    """Represents a business event fact (confirmed or estimated)."""
    billing_rule_id: object
    trigger_event: str
    actual_trigger_date: Optional[date] = None
    expected_trigger_date: Optional[date] = None
    status: str = 'confirmed'  # pending, confirmed, canceled, draft
    source_id: str = ''
    event_code: str = ''
    event_amount: Optional[Decimal] = None
    event_percentage: Optional[Decimal] = None
    pk: Optional[object] = None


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
    schedule_state: str  # firm, estimated, pending_trigger, draft, confirmed
    can_generate: bool
    skip_reason_code: str
    skip_reason: str
    trigger_record_id: Optional[object] = None
    trigger_record: Optional[Any] = None
    segments_data: List[Dict[str, Any]] = field(default_factory=list)
    calculation_basis: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_future(self) -> bool:
        """Indicates if batch is in the future or pending event confirmation."""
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
        if self.schedule_state == 'pending_trigger':
            return 'untriggered'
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
            'idempotent_key': self.idempotent_key if self.can_generate or self.skip_reason_code == 'already_exists' else '',
            'will_create': self.can_generate,
            'reason_code': self.skip_reason_code if not self.can_generate else 'ready',
            'reason': self.skip_reason if not self.can_generate else '可生成',
            'status_label': '待生成' if self.can_generate else ('已存在' if self.skip_reason_code == 'already_exists' else '跳过'),
            'trigger_fact': self.trigger_record,
            'trigger_date': getattr(self.trigger_record, 'actual_trigger_date', None) if self.trigger_record else None,
            'receivable_date': self.receivable_date,
            'due_date': self.due_date,
            'batch': self,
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
    trigger_records: Sequence[Any] = (),
    existing_lines: Sequence[Any] = (),
    today: Optional[date] = None,
    scan_start: Optional[date] = None,
    scan_end: Optional[date] = None,
    billing_period: Optional[str] = None,
) -> List[ReceivableBatch]:
    """Single unified entry point producing ReceivableBatch instances.

    Handles recurring rules and stage rules (single milestone & multi-batch delivery).
    """
    today = today or date.today()
    batches: List[ReceivableBatch] = []

    # Map existing lines by idempotent_key and track active/draft/confirmed status
    existing_by_key: Dict[str, Dict[str, Any]] = {}
    for el in existing_lines:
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

        periods_to_scan = []
        if billing_period:
            p_start, p_end = _period_bounds(billing_period)
            for rule in recurring_rules:
                cycle = _value(rule, 'billing_cycle', 'month')
                c_start, c_end, b_period = _get_cycle_bounds(p_start, cycle)
                item = (b_period, c_start, c_end)
                if item not in periods_to_scan:
                    periods_to_scan.append(item)
        else:
            earliest_date = scan_start or line_start or date(today.year, 1, 1)
            latest_date = scan_end or _add_months(today, 12)
            cur_date = earliest_date
            while cur_date <= latest_date:
                active_rule = next(
                    (
                        r for r in recurring_rules
                        if (_value(r, 'valid_from') or date.min) <= cur_date <= (_value(r, 'valid_to') or date.max)
                    ),
                    recurring_rules[0],
                )
                cycle = _value(active_rule, 'billing_cycle', 'month')
                c_start, c_end, b_period = _get_cycle_bounds(cur_date, cycle)
                item = (b_period, c_start, c_end)
                if item not in periods_to_scan:
                    periods_to_scan.append(item)
                cur_date = c_end + timedelta(days=1)

        for b_period, c_start, c_end in periods_to_scan:
            matching_segments = []
            rule_ids = set()

            for rule in recurring_rules:
                r_start = _value(rule, 'valid_from') or line_start
                r_end = _value(rule, 'valid_to') or line_end

                act_start = max(c_start, r_start)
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

            rec_date, due_date = _resolve_billing_dates(
                primary_rule, c_start, c_end, actual_service_start
            )

            idempotent_key = (
                f"rec-line-{line_id}-cycle-{c_start:%Y%m%d}-{c_end:%Y%m%d}"
            )

            existing_info = existing_by_key.get(idempotent_key)
            if existing_info:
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
                    'cycle_start': c_start,
                    'cycle_end': c_end,
                    'segments_count': len(matching_segments),
                },
            ))

    # -------------------------------------------------------------
    # 2. Process Stage Rules (Milestone & One_Time) per Rule
    # -------------------------------------------------------------
    for line_id, line in lines_by_id.items():
        line_start = _value(line, 'valid_from')
        line_end = _value(line, 'valid_to')
        line_rules = rules_by_line.get(line_id, [])
        stage_rules = [
            r for r in line_rules
            if _value(r, 'rule_type') in STAGE_RULE_TYPES
            and _value(r, 'is_active', True)
            and _value(r, 'status', 'effective') == 'effective'
        ]

        for rule in stage_rules:
            rule_id = _identity(rule)
            rule_type = _value(rule, 'rule_type')
            mode = _value(rule, 'stage_amount_mode', 'full')
            total_cap = _resolve_stage_rule_total_cap(rule, line)
            offset_days = int(_value(rule, 'trigger_offset_days', 0) or 0)
            payment_term = int(_value(rule, 'payment_term_days', 30) or 30)
            target_event = _value(rule, 'trigger_event', '')

            # Filter trigger records belonging to this rule & matching trigger_event
            matching_events = [
                ev for ev in trigger_records
                if str(_value(ev, 'billing_rule_id')) == str(rule_id)
                and _value(ev, 'trigger_event') == target_event
                and _value(ev, 'status') not in ('canceled', 'draft')
            ]

            consumed_billed = ZERO
            for k, info in existing_by_key.items():
                if f"-rule-{rule_id}-" in k or f"-{rule_id}-" in k:
                    consumed_billed += Decimal(str(info['amount']))

            confirmed_unbilled = ZERO
            estimated_total = ZERO

            # Case: Multiple distinct confirmed dates for a single full-milestone rule -> Ambiguous
            confirmed_dates = set(
                _value(ev, 'actual_trigger_date')
                for ev in matching_events
                if _value(ev, 'status', 'confirmed') == 'confirmed' and _value(ev, 'actual_trigger_date')
            )
            if mode == 'full' and len(confirmed_dates) > 1:
                # Ambiguous trigger
                batches.append(ReceivableBatch(
                    idempotent_key='',
                    contract_line_id=line_id,
                    contract_line=line,
                    billing_rule_ids=(rule_id,),
                    rule=rule,
                    rule_type=rule_type,
                    service_start=None,
                    service_end=None,
                    canonical_cycle_start=None,
                    canonical_cycle_end=None,
                    billing_period=billing_period or '',
                    amount=total_cap,
                    receivable_date=None,
                    due_date=None,
                    schedule_state='pending_trigger',
                    can_generate=False,
                    skip_reason_code='ambiguous_trigger',
                    skip_reason='存在多个不同的已确认触发日期',
                ))
                continue

            events_to_process = list(matching_events)

            # If no matching events found
            if not events_to_process:
                remaining_cap = max(ZERO, total_cap - consumed_billed)
                if remaining_cap > ZERO:
                    batches.append(ReceivableBatch(
                        idempotent_key='',
                        contract_line_id=line_id,
                        contract_line=line,
                        billing_rule_ids=(rule_id,),
                        rule=rule,
                        rule_type=rule_type,
                        service_start=None,
                        service_end=None,
                        canonical_cycle_start=None,
                        canonical_cycle_end=None,
                        billing_period=billing_period or '',
                        amount=remaining_cap,
                        receivable_date=None,
                        due_date=None,
                        schedule_state='pending_trigger',
                        can_generate=False,
                        skip_reason_code='awaiting_trigger',
                        skip_reason='业务事件尚未发生或确认',
                    ))
                continue

            for ev in events_to_process:
                ev_id = _value(ev, 'pk') or _value(ev, 'event_code') or _identity(ev) or '1'
                ev_status = _value(ev, 'status', 'confirmed')
                ev_actual_date = _value(ev, 'actual_trigger_date')
                ev_expected_date = _value(ev, 'expected_trigger_date')

                amt = _value(ev, 'event_amount')
                if amt is None:
                    pct = _value(ev, 'event_percentage')
                    if pct is not None:
                        amt = (total_cap * Decimal(str(pct)) / Decimal('100')).quantize(CENT)
                    else:
                        amt = total_cap
                else:
                    amt = Decimal(str(amt))

                if mode == 'full':
                    idempotent_key = f"stage-line-{line_id}-rule-{rule_id}-full"
                else:
                    idempotent_key = f"stage-line-{line_id}-rule-{rule_id}-event-{ev_id}"

                existing_info = existing_by_key.get(idempotent_key)
                can_generate = False
                skip_code = ''
                skip_reason = ''

                if existing_info:
                    confirm_status = existing_info['confirm_status']
                    schedule_state = 'confirmed' if confirm_status == 'confirmed' else 'draft'
                    can_generate = False
                    skip_code = 'already_exists'
                    skip_reason = '已存在，不重复生成'
                    rec_date = ev_actual_date + timedelta(days=offset_days) if ev_actual_date else None
                elif ev_status == 'confirmed' and ev_actual_date:
                    # Check contract line validity
                    if ev_actual_date < line_start or (line_end and ev_actual_date > line_end):
                        rec_date = ev_actual_date + timedelta(days=offset_days)
                        schedule_state = 'firm'
                        can_generate = False
                        skip_code = 'trigger_outside_validity'
                        skip_reason = '触发日期不在合同项有效期内'
                    else:
                        rec_date = ev_actual_date + timedelta(days=offset_days)
                        schedule_state = 'firm'
                        confirmed_unbilled += amt

                        if rec_date > today:
                            can_generate = False
                            skip_code = 'not_due'
                            skip_reason = f'未到出账日期 ({rec_date})'
                        elif billing_period:
                            p_start, p_end = _period_bounds(billing_period)
                            if not (p_start <= rec_date <= p_end):
                                can_generate = False
                                skip_code = 'receivable_outside_period'
                                skip_reason = '应收形成日期不在当前账期'
                            else:
                                can_generate = True
                                skip_code = ''
                                skip_reason = '可生成'
                        else:
                            can_generate = True
                            skip_code = ''
                            skip_reason = '可出账'
                elif ev_expected_date:
                    rec_date = ev_expected_date + timedelta(days=offset_days)
                    schedule_state = 'estimated'
                    estimated_total += amt
                    can_generate = False
                    skip_code = 'awaiting_confirmation'
                    skip_reason = '事件尚未确认达成，仅为预计排期'
                else:
                    rec_date = None
                    schedule_state = 'pending_trigger'
                    can_generate = False
                    skip_code = 'awaiting_trigger'
                    skip_reason = '业务事件尚未发生或确认'

                due_date = rec_date + timedelta(days=payment_term) if rec_date else None
                b_period = f"{rec_date.year:04d}-{rec_date.month:02d}" if rec_date else (billing_period or '')

                act_start = rec_date if can_generate else None
                act_end = rec_date if can_generate else None

                batches.append(ReceivableBatch(
                    idempotent_key=idempotent_key,
                    contract_line_id=line_id,
                    contract_line=line,
                    billing_rule_ids=(rule_id,),
                    rule=rule,
                    rule_type=rule_type,
                    service_start=act_start,
                    service_end=act_end,
                    canonical_cycle_start=rec_date,
                    canonical_cycle_end=rec_date,
                    billing_period=b_period,
                    amount=amt,
                    receivable_date=rec_date,
                    due_date=due_date,
                    schedule_state=schedule_state,
                    can_generate=can_generate,
                    skip_reason_code=skip_code,
                    skip_reason=skip_reason,
                    trigger_record_id=_identity(ev),
                    trigger_record=ev,
                    segments_data=[{
                        'rule': rule,
                        'rule_id': rule_id,
                        'segment_start': rec_date or today,
                        'segment_end': rec_date or today,
                        'unit_price': amt,
                        'quantity': Decimal('1'),
                        'amount': amt,
                        'snapshot': {
                            'rule_type': rule_type,
                            'trigger_event': target_event,
                            'trigger_offset_days': offset_days,
                            'event_id': ev_id,
                        },
                    }],
                ))

            # Residual Unallocated Forecast (Pending Trigger)
            pending_balance = total_cap - consumed_billed - confirmed_unbilled - estimated_total
            if pending_balance > ZERO and not billing_period:
                batches.append(ReceivableBatch(
                    idempotent_key=f"stage-line-{line_id}-rule-{rule_id}-pending-balance",
                    contract_line_id=line_id,
                    contract_line=line,
                    billing_rule_ids=(rule_id,),
                    rule=rule,
                    rule_type=rule_type,
                    service_start=None,
                    service_end=None,
                    canonical_cycle_start=None,
                    canonical_cycle_end=None,
                    billing_period='',
                    amount=pending_balance,
                    receivable_date=None,
                    due_date=None,
                    schedule_state='pending_trigger',
                    can_generate=False,
                    skip_reason_code='awaiting_trigger',
                    skip_reason='待条件触发（尚未登记业务事件）',
                    trigger_record_id=None,
                    trigger_record=None,
                ))

    return batches


def build_receivable_generation_preview(
    contract_lines: Sequence[Any],
    billing_rules: Sequence[Any],
    billing_period: str,
    *,
    trigger_facts: Sequence[Any] = (),
    existing_idempotent_keys: Sequence[str] = (),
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
        trigger_records=trigger_facts,
        existing_lines=existing_mock_lines,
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
