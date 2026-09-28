"""Calendar-year receivable roll-forward, reconstructed from effective records."""
from datetime import date
from decimal import Decimal


ZERO = Decimal('0')


def build_fiscal_summary(event_rows, *, fiscal_year=None, today=None):
    today = today or date.today()
    years = {today.year}
    for row in event_rows:
        dates = [row.get('receivable_date')]
        dates.extend(getattr(a.receipt, 'receipt_date', None)
                     for a in row.get('receipt_allocations', ()) if a.status == 'active')
        dates.extend(a.adjustment_date for a in row.get('adjustment_records', ())
                     if a.status == 'confirmed')
        years.update(d.year for d in dates if d and d <= today)
    years = set(range(min(years), today.year + 1))
    selected = str(fiscal_year or today.year)
    if selected != 'all' and selected not in {str(year) for year in years}:
        selected = str(today.year)
    start = None if selected == 'all' else date(int(selected), 1, 1)
    cutoff = today if start is None else min(today, date(start.year, 12, 31))
    totals = dict.fromkeys(('opening', 'additions', 'adjustments', 'receipts', 'closing', 'overdue'), ZERO)
    contract_ids = set()
    months = {}
    for year in (sorted(years) if start is None else [start.year]):
        for month in range(1, 13):
            key = f'{year:04d}-{month:02d}'
            months[key] = dict(key=key, label=f'{year}年{month:02d}月',
                               additions=ZERO, adjustments=ZERO, receipts=ZERO, details=[],
                               future=date(year, month, 1) > cutoff)
    closing_details = []

    def record(row, day, kind, amount):
        month = months.get(day.strftime('%Y-%m'))
        if not month or day > cutoff or not amount:
            return
        month[kind] += amount
        month['details'].append({
            'contract': getattr(row.get('bill'), 'contract', None),
            'source': row.get('line'), 'source_url': row.get('line_url', ''),
            'date': day, 'kind': kind,
            'kind_label': {'additions': '新增应收', 'adjustments': '应收调整', 'receipts': '实际回款'}[kind],
            'amount': amount,
        })

    for row in event_rows:
        formed = row.get('receivable_date')
        if (not row.get('is_confirmed') or not formed or formed > cutoff
                or getattr(row.get('line'), 'status', 'active') != 'active'):
            continue
        adjustments = [a for a in row.get('adjustment_records', ()) if a.status == 'confirmed']
        # Undated legacy corrections remain part of the original balance.
        base = (row.get('net_amount') or ZERO) - sum((a.amount for a in adjustments), ZERO)
        record(row, formed, 'additions', base)
        before = ZERO
        changes = ZERO
        for adjustment in adjustments:
            effective_date = max(formed, adjustment.adjustment_date)
            if effective_date <= cutoff:
                if start and effective_date < start:
                    before += adjustment.amount
                else:
                    changes += adjustment.amount
                    record(row, effective_date, 'adjustments', adjustment.amount)
        paid_before = ZERO
        paid_during = ZERO
        for allocation in row.get('receipt_allocations', ()):
            receipt_date = getattr(allocation.receipt, 'receipt_date', None)
            if allocation.status != 'active' or not receipt_date or receipt_date > cutoff:
                continue
            if start and receipt_date < start:
                paid_before += allocation.allocated_amount
            else:
                paid_during += allocation.allocated_amount
                record(row, receipt_date, 'receipts', allocation.allocated_amount)
        opening = (base + before if start and formed < start else ZERO) - paid_before
        addition = base if not start or formed >= start else ZERO
        closing = opening + addition + changes - paid_during
        totals['opening'] += opening
        totals['additions'] += addition
        totals['adjustments'] += changes
        totals['receipts'] += paid_during
        totals['closing'] += closing
        due = row.get('due_date')
        if due and due < cutoff:
            totals['overdue'] += max(closing, ZERO)
        if closing:
            closing_details.append({
                'contract': getattr(row.get('bill'), 'contract', None),
                'source': row.get('line'), 'source_url': row.get('line_url', ''),
                'receivable_date': formed, 'due_date': due,
                'opening': opening, 'additions': addition, 'adjustments': changes,
                'receipts': paid_during, 'closing': closing,
                'overdue': max(closing, ZERO) if due and due < cutoff else ZERO,
            })
        if any((opening, addition, changes, paid_during, closing)):
            contract_id = getattr(row.get('bill'), 'contract_id', None)
            if contract_id is not None:
                contract_ids.add(contract_id)
    balance = totals['opening']
    scale = max((max(m['additions'], m['receipts']) for m in months.values()), default=ZERO)
    for month in months.values():
        month['opening'] = balance
        balance += month['additions'] + month['adjustments'] - month['receipts']
        month['closing'] = balance
        for key in ('additions', 'receipts'):
            month[f'{key}_percent'] = max(month[key], ZERO) / scale * 100 if scale > ZERO else ZERO
        month['details'].sort(key=lambda item: (item['date'], item['kind']))
        month['export_details'] = month['details']
        month['detail_count'] = len(month['details'])
        month['details'] = month['details'][:200]
    closing_details.sort(key=lambda item: (item['due_date'] or date.max, str(item['source'])))
    return {
        'selected': selected,
        'years': sorted(years, reverse=True),
        'all_periods': selected == 'all',
        'start': start,
        'cutoff': cutoff,
        'totals': totals,
        'contract_count': len(contract_ids),
        'months': list(months.values()),
        'closing_details': closing_details[:200],
        'closing_export_details': closing_details,
        'closing_count': len(closing_details),
    }
