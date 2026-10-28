"""Read-only calendar and date-range preview using the billing decision engine."""

from datetime import date
from decimal import Decimal
import hashlib
import json

from .revenue_generation import _value, calculate_receivable_batches


ZERO = Decimal('0')
STATES = ('generated', 'ready', 'pending')


def summarize(rows):
    result = {f'{state}_{suffix}': (0 if suffix == 'count' else ZERO)
              for state in STATES for suffix in ('count', 'amount')}
    result.update(draft_count=0, confirmed_count=0, unknown_count=0)
    for row in rows:
        state = row['calendar_state']
        result[f'{state}_count'] += 1
        if row['amount'] is None:
            result['unknown_count'] += 1
        else:
            result[f'{state}_amount'] += row['amount']
        if state == 'generated':
            key = 'confirmed_count' if row['confirm_status'] == 'confirmed' else 'draft_count'
            result[key] += 1
    return result


def build_generation_calendar(contract_lines, billing_rules, existing_lines, year, *, today=None):
    today = today or date.today()
    start, end = date(year, 1, 1), date(year, 12, 31)
    batches = calculate_receivable_batches(
        contract_lines, billing_rules, existing_lines=existing_lines,
        today=today, receivable_start=start, receivable_end=end,
    )
    rows, undated, seen = [], [], set()
    for batch in batches:
        if batch.skip_reason_code == 'already_exists':
            continue  # Generated rows use persisted dates and money below.
        identity = batch.idempotent_key or (
            batch.contract_line_id, batch.billing_rule_ids, batch.skip_reason_code,
            batch.receivable_date, batch.amount,
        )
        if identity in seen:
            continue
        seen.add(identity)
        row = batch.to_preview_row()
        row.update(
            calendar_state='ready' if batch.can_generate else 'pending',
            status_label='可生成' if batch.can_generate else '未生成',
            period_start=batch.canonical_cycle_start or batch.service_start,
            period_end=batch.canonical_cycle_end or batch.service_end,
            active_start=batch.service_start, active_end=batch.service_end,
            bill=None, confirm_status='',
        )
        if batch.receivable_date is None:
            undated.append(row)
        else:
            rows.append(row)

    for line in existing_lines:
        if _value(line, 'status', 'active') != 'active' or _value(_value(line, 'bill'), 'confirm_status') == 'canceled':
            continue
        bill = _value(line, 'bill')
        rec_date = _value(line, 'receivable_date')
        row = {
            'calendar_state': 'generated', 'status_label': '已生成',
            'confirm_status': _value(bill, 'confirm_status', 'draft'),
            'contract_line': _value(line, 'contract_line'), 'rule': _value(line, 'billing_rule'),
            'amount': _value(line, 'net_amount', _value(line, 'amount', ZERO)),
            'calculation_basis': _value(line, 'calculation_snapshot', {}),
            'receivable_date': rec_date, 'due_date': _value(line, 'due_date'),
            'period_start': _value(line, 'start_date'), 'period_end': _value(line, 'end_date'),
            'will_create': False, 'bill': bill, 'reason': '已有有效应收明细，不重复生成',
        }
        if rec_date is None:
            undated.append(row)
        elif start <= rec_date <= end:
            rows.append(row)
    rows.sort(key=lambda row: (row['receivable_date'], str(row['contract_line']), row['calendar_state']))
    months = []
    for month in range(1, 13):
        month_rows = [row for row in rows if row['receivable_date'].month == month]
        months.append({'month': month, 'rows': month_rows, **summarize(month_rows)})
    return {'year': year, 'months': months, 'rows': rows, 'undated': undated, **summarize(rows),
            '_calculation_context': (contract_lines, billing_rules, existing_lines, today)}


def select_generation_range(calendar, start, end):
    rows = [row for row in calendar['rows'] if start <= row['receivable_date'] <= end]
    context = calendar.get('_calculation_context')
    if context:
        lines, rules, existing, today = context
        engineering = lines
        if engineering:
            scoped = calculate_receivable_batches(
                engineering, rules, existing_lines=existing, today=today,
                receivable_start=start, receivable_end=end,
            )
            by_key = {batch.idempotent_key: batch for batch in scoped}
            updated = []
            for row in rows:
                row = row.copy()
                batch = row.get('batch')
                if batch:
                    batch = by_key.get(batch.idempotent_key, batch)
                    row.update(batch.to_preview_row())
                    row.update(calendar_state='ready' if batch.can_generate else 'pending',
                               status_label='可生成' if batch.can_generate else '未生成')
                updated.append(row)
            rows = updated
    summary = summarize(rows)
    return {
        'rows': rows, 'period_start': start, 'period_end': end, **summary,
        'create_count': summary['ready_count'], 'create_total': summary['ready_amount'],
        'skip_count': len(rows) - summary['ready_count'],
    }


def generation_fingerprint(preview):
    """Detect changed candidates, price/quantity, dates and split calculations."""
    candidates = []
    for row in preview['rows']:
        if not row['will_create']:
            continue
        batch = row['batch']
        candidates.append({
            'key': row['idempotent_key'], 'amount': row['amount'],
            'date': row['receivable_date'], 'due': row['due_date'],
            'start': row['active_start'], 'end': row['active_end'],
            'rules': batch.billing_rule_ids,
            'basis': batch.calculation_basis,
            'segments': [{key: value for key, value in segment.items() if key != 'rule'}
                         for segment in batch.segments_data],
        })
    candidates.sort(key=lambda item: item['key'])
    payload = json.dumps(candidates, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()
