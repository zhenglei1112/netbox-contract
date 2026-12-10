from datetime import date
from decimal import Decimal


ZERO = Decimal('0')


def _sum(values):
    return sum(values, ZERO)


def _progress_pct(part, total):
    if total <= ZERO or part <= ZERO:
        return 0, 0
    raw = int((part * Decimal('100') / total).quantize(Decimal('1')))
    return raw, min(raw, 100)


def _bar_metrics(*, net_amount, mapped_amount, receipted_amount, overdue_amount, is_confirmed, is_forecast=False):
    if is_forecast:
        return {
            'receivable_bar_tone': 'forecast',
            'invoice_pct': 0,
            'invoice_bar_pct': 0,
            'invoice_bar_tone': 'empty',
            'receipt_pct': 0,
            'receipt_bar_pct': 0,
            'receipt_bar_tone': 'empty',
        }
    inv_pct, inv_bar = _progress_pct(mapped_amount, net_amount)
    rec_pct, rec_bar = _progress_pct(receipted_amount, net_amount)
    if mapped_amount > net_amount:
        inv_tone = 'danger'
    elif mapped_amount >= net_amount and net_amount > ZERO:
        inv_tone = 'info'
    elif mapped_amount > ZERO:
        inv_tone = 'warning'
    else:
        inv_tone = 'empty'

    if receipted_amount > net_amount or overdue_amount > ZERO:
        rec_tone = 'danger'
    elif receipted_amount >= net_amount and net_amount > ZERO:
        rec_tone = 'success'
    elif receipted_amount > ZERO:
        rec_tone = 'teal'
    else:
        rec_tone = 'empty'

    return {
        'receivable_bar_tone': 'primary' if is_confirmed else 'draft',
        'invoice_pct': inv_pct,
        'invoice_bar_pct': inv_bar,
        'invoice_bar_tone': inv_tone,
        'receipt_pct': rec_pct,
        'receipt_bar_pct': rec_bar,
        'receipt_bar_tone': rec_tone,
    }


def _document_links(documents, url_for):
    """One link per document, even when several details cover one receivable."""
    unique = {}
    for document in documents:
        unique.setdefault(getattr(document, 'pk', id(document)), {'document': document, 'url': url_for(document)})
    return list(unique.values())


def _collection_status(*, net_amount, mapped_amount, receipted_amount, overdue_amount):
    if mapped_amount > net_amount or receipted_amount > net_amount:
        return 'error', '金额异常', 'danger'
    if overdue_amount > ZERO:
        return 'overdue', '逾期未收', 'danger'
    if receipted_amount >= net_amount and net_amount > ZERO:
        return 'paid', '已结清', 'success'
    if receipted_amount > ZERO:
        return 'partial_receipt', '部分收款', 'warning'
    if mapped_amount >= net_amount and net_amount > ZERO:
        return 'invoiced', '已开票', 'info'
    if mapped_amount > ZERO:
        return 'partial_invoice', '部分开票', 'warning'
    return 'uninvoiced', '待开票', 'muted'


def build_revenue_event_rows(
    receivable_lines,
    invoice_mappings,
    receipt_allocations,
    *,
    url_for=None,
    today=None,
):
    """Project receivable facts into one row per receivable line."""
    today = today or date.today()
    url_for = url_for or (lambda _obj: '')

    mappings_by_line = {}
    for mapping in invoice_mappings:
        mappings_by_line.setdefault(mapping.receivable_line_id, []).append(mapping)

    allocations_by_line = {}
    allocations_by_mapping = {}
    for allocation in receipt_allocations:
        allocations_by_line.setdefault(allocation.receivable_line_id, []).append(allocation)
        if allocation.invoice_mapping_id:
            allocations_by_mapping.setdefault(allocation.invoice_mapping_id, []).append(allocation)

    rows = []
    for line in receivable_lines:
        bill = line.bill
        receivable_date = line.receivable_date
        due_date = line.due_date
        line_mappings = mappings_by_line.get(line.pk, [])
        line_allocations = allocations_by_line.get(line.pk, [])
        active_mappings = [mapping for mapping in line_mappings if mapping.status == 'active']
        active_allocations = [allocation for allocation in line_allocations if allocation.status == 'active']
        mapped_amount = _sum(mapping.mapped_amount for mapping in active_mappings)
        receipted_amount = _sum(allocation.allocated_amount for allocation in active_allocations)
        uninvoiced_amount = line.net_amount - mapped_amount
        unreceived_amount = line.net_amount - receipted_amount
        is_confirmed = bill.confirm_status == 'confirmed'
        overdue_amount = (
            max(unreceived_amount, ZERO) if is_confirmed and due_date and due_date < today else ZERO
        )
        collection_status, collection_status_label, risk_level = _collection_status(
            net_amount=line.net_amount,
            mapped_amount=mapped_amount,
            receipted_amount=receipted_amount,
            overdue_amount=overdue_amount,
        )

        rows.append(
            {
                'event_key': f'receivable-line:{line.pk}',
                'event_dom_id': f'receivable-event-{line.pk}',
                'line': line,
                'line_url': url_for(line),
                'bill': bill,
                'bill_url': url_for(bill),
                'contract_line': line.contract_line,
                'contract_line_url': url_for(line.contract_line),
                'billing_rule': line.billing_rule,
                'billing_period': bill.billing_period,
                'receivable_date': receivable_date,
                'due_date': due_date,
                'amount': line.amount,
                'sla_deduction': getattr(line, 'sla_deduction', ZERO),
                'net_amount': line.net_amount,
                'mapped_amount': mapped_amount,
                'receipted_amount': receipted_amount,
                'uninvoiced_amount': uninvoiced_amount,
                'unreceived_amount': unreceived_amount,
                'overdue_amount': overdue_amount,
                'collection_status': collection_status,
                'collection_status_label': collection_status_label,
                'risk_level': risk_level,
                'has_amount_error': mapped_amount > line.net_amount or receipted_amount > line.net_amount,
                'is_confirmed': is_confirmed,
                'confirm_status': bill.confirm_status,
                'coordination_status': getattr(bill, 'coordination_status', 'pending'),
                'coordination_status_label': getattr(
                    bill, 'get_coordination_status_display', lambda: '待协调/跟进中'
                )(),
                'expected_pay_date': getattr(bill, 'expected_pay_date', None),
                'coordination_notes': getattr(bill, 'coordination_notes', ''),
                'invoice_links': _document_links(
                    (mapping.invoice_line.invoice for mapping in active_mappings), url_for),
                'receipt_links': _document_links(
                    (allocation.receipt for allocation in line_allocations if allocation.status == 'active'), url_for),
                'mappings': [
                    {
                        'mapping': mapping,
                        'mapping_url': url_for(mapping),
                        'invoice_line': mapping.invoice_line,
                        'invoice': mapping.invoice_line.invoice,
                        'invoice_url': url_for(mapping.invoice_line.invoice),
                        'mapped_amount': mapping.mapped_amount,
                        'receipt_allocations': allocations_by_mapping.get(mapping.pk, []),
                        'receipt_amount': _sum(
                            allocation.allocated_amount
                            for allocation in allocations_by_mapping.get(mapping.pk, [])
                            if allocation.status == 'active'
                        ),
                    }
                    for mapping in line_mappings
                ],
                'receipt_allocations': line_allocations,
                **_bar_metrics(
                    net_amount=line.net_amount,
                    mapped_amount=mapped_amount,
                    receipted_amount=receipted_amount,
                    overdue_amount=overdue_amount,
                    is_confirmed=is_confirmed,
                ),
            }
        )

    return rows


def summarize_revenue_events(rows, receivable_bills):
    """Return execution totals from facts and reconciliation against bill caches."""
    confirmed_rows = [row for row in rows if row['is_confirmed']]
    confirmed_bills = [bill for bill in receivable_bills if bill.confirm_status == 'confirmed']

    calculated_receivable_total = _sum(row['net_amount'] for row in confirmed_rows)
    calculated_invoiced_total = _sum(row['mapped_amount'] for row in confirmed_rows)
    calculated_receipt_total = _sum(row['receipted_amount'] for row in confirmed_rows)
    overdue_total = _sum(row['overdue_amount'] for row in confirmed_rows)

    cached_receivable_total = _sum(bill.net_amount for bill in confirmed_bills)
    cached_invoiced_total = _sum(bill.invoiced_amount for bill in confirmed_bills)
    cached_receipt_total = _sum(bill.receipted_amount for bill in confirmed_bills)

    differences = {
        'receivable': cached_receivable_total - calculated_receivable_total,
        'invoiced': cached_invoiced_total - calculated_invoiced_total,
        'receipt': cached_receipt_total - calculated_receipt_total,
    }

    return {
        'receivable_total': calculated_receivable_total,
        'invoiced_total': calculated_invoiced_total,
        'receipt_total': calculated_receipt_total,
        'overdue_total': overdue_total,
        'uninvoiced_total': calculated_receivable_total - calculated_invoiced_total,
        'unreceived_total': calculated_receivable_total - calculated_receipt_total,
        'open_item_count': sum(
            1 for row in confirmed_rows if row['unreceived_amount'] > ZERO or row['uninvoiced_amount'] > ZERO
        ),
        'confirmed_rows': confirmed_rows,
        'confirmed_bills': confirmed_bills,
        'reconciliation': {
            'has_mismatch': any(value != ZERO for value in differences.values()),
            'calculated_receivable_total': calculated_receivable_total,
            'calculated_invoiced_total': calculated_invoiced_total,
            'calculated_receipt_total': calculated_receipt_total,
            'cached_receivable_total': cached_receivable_total,
            'cached_invoiced_total': cached_invoiced_total,
            'cached_receipt_total': cached_receipt_total,
            'differences': differences,
        },
    }


_FORECAST_ERROR_CODES = frozenset((
    'stage_cap_exceeded',
    'invalid_stage_amount',
    'invalid_stage_batch',
    'negative_stage_delta',
    'receivable_outside_validity',
))


def _forecast_status_meta(batch):
    if batch.is_billable:
        return 'forecast:billable', '待生成账单 (可出账)', 'info'
    if batch.status == 'pending_date':
        return 'forecast:pending_date', batch.skip_reason or '待补日期', 'warning'
    if batch.skip_reason_code in _FORECAST_ERROR_CODES:
        return f'forecast:{batch.skip_reason_code}', batch.skip_reason or '规则异常', 'danger'
    if batch.skip_reason_code == 'paused':
        return 'forecast:paused', batch.skip_reason or '已作废，等待人工重新出账', 'warning'
    if batch.skip_reason_code == 'not_due' or batch.is_future:
        return 'forecast:future', f'未来应收 ({batch.billing_period or "未到期"})', 'muted'
    code = batch.skip_reason_code or batch.status or 'unbilled'
    return f'forecast:{code}', batch.skip_reason or batch.status or '未出账', 'muted'


def _line_identity(line):
    if line is None:
        return None
    return getattr(line, 'pk', getattr(line, 'id', None))


def build_unified_receivable_rows(chain_rows, forecast_batches=(), *, url_for=None):
    """Full outer join between billed event rows and forecast batches."""
    url_for = url_for or (lambda _obj: '')

    row_by_line_id = {}
    for idx, row in enumerate(chain_rows):
        lid = _line_identity(row.get('line'))
        if lid is not None:
            row_by_line_id[lid] = (idx, row)

    consumed_indices = set()
    unified = []

    for batch in forecast_batches:
        matched = row_by_line_id.get(getattr(batch, 'existing_line_id', None))
        if matched is not None:
            idx, chain_row = matched
            consumed_indices.add(idx)
            merged = dict(chain_row)
            line = chain_row.get('line')
            merged.update({
                'is_forecast': False,
                'is_future_forecast': False,
                'batch': batch,
                'rule': batch.rule,
                'rule_url': url_for(batch.rule) if batch.rule else '',
                'service_start': batch.canonical_cycle_start or getattr(line, 'start_date', None),
                'service_end': batch.canonical_cycle_end or getattr(line, 'end_date', None),
                'forecast_amount': batch.amount,
            })
            unified.append(merged)
            continue

        if batch.skip_reason_code == 'already_exists':
            continue

        status_key, status_label, risk_level = _forecast_status_meta(batch)
        is_future_forecast = bool(
            (batch.skip_reason_code == 'not_due' or batch.is_future)
            and not batch.is_billable
            and batch.status != 'pending_date'
            and batch.skip_reason_code not in _FORECAST_ERROR_CODES
            and batch.skip_reason_code != 'paused'
        )
        unified.append({
            'event_key': f'forecast-batch:{batch.idempotent_key}',
            'event_dom_id': '',
            'is_forecast': True,
            'is_future_forecast': is_future_forecast,
            'batch': batch,
            'line': None,
            'line_url': '',
            'bill': None,
            'bill_url': '',
            'contract_line': batch.contract_line,
            'contract_line_url': url_for(batch.contract_line) if batch.contract_line else '',
            'billing_rule': batch.rule,
            'rule': batch.rule,
            'rule_url': url_for(batch.rule) if batch.rule else '',
            'billing_period': batch.billing_period or '',
            'service_start': batch.canonical_cycle_start,
            'service_end': batch.canonical_cycle_end,
            'receivable_date': batch.receivable_date,
            'due_date': batch.due_date,
            'amount': ZERO,
            'sla_deduction': ZERO,
            'forecast_amount': batch.amount,
            'net_amount': ZERO,
            'mapped_amount': ZERO,
            'receipted_amount': ZERO,
            'uninvoiced_amount': ZERO,
            'unreceived_amount': ZERO,
            'overdue_amount': ZERO,
            'collection_status': status_key,
            'collection_status_label': status_label,
            'risk_level': risk_level,
            'has_amount_error': False,
            'is_confirmed': False,
            'confirm_status': '',
            'coordination_status': '',
            'coordination_status_label': '',
            'expected_pay_date': None,
            'coordination_notes': '',
            'invoice_links': [],
            'receipt_links': [],
            'mappings': [],
            'receipt_allocations': [],
            **_bar_metrics(
                net_amount=ZERO,
                mapped_amount=ZERO,
                receipted_amount=ZERO,
                overdue_amount=ZERO,
                is_confirmed=False,
                is_forecast=True,
            ),
        })

    for idx, chain_row in enumerate(chain_rows):
        if idx in consumed_indices:
            continue
        item = dict(chain_row)
        line = chain_row.get('line')
        rule = chain_row.get('billing_rule')
        item.setdefault('is_forecast', False)
        item.setdefault('is_future_forecast', False)
        item.setdefault('batch', None)
        item.setdefault('rule', rule)
        item.setdefault('rule_url', url_for(rule) if rule else '')
        item.setdefault('service_start', getattr(line, 'start_date', None))
        item.setdefault('service_end', getattr(line, 'end_date', None))
        item.setdefault('forecast_amount', ZERO)
        if 'invoice_bar_tone' not in item:
            item.update(_bar_metrics(
                net_amount=item.get('net_amount', ZERO),
                mapped_amount=item.get('mapped_amount', ZERO),
                receipted_amount=item.get('receipted_amount', ZERO),
                overdue_amount=item.get('overdue_amount', ZERO),
                is_confirmed=bool(item.get('is_confirmed')),
            ))
        unified.append(item)

    if forecast_batches:
        unified.sort(key=lambda row: (
            row.get('receivable_date') or date.max,
            row.get('billing_period') or '',
            1 if row.get('is_forecast') else 0,
        ))
    return unified
