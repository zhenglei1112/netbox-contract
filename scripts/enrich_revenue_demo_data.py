"""Complete compound relationships and inactive-history demo scenarios.

Run once after replace_revenue_demo_data.py --apply. Uses the same temporary
NETBOX_DEMO_AUTH environment variable and never touches non-revenue models.
"""
from collections import defaultdict
from decimal import Decimal

import replace_revenue_demo_data as s


def main():
    data = {m: s.all_rows(m) for m in s.MODELS}
    if len(data['contracts']) != 20 or any(not c['contract_code'].startswith(s.PREFIX) for c in data['contracts']):
        raise RuntimeError('Expected exactly the 20 newly imported demo contracts')
    if any(m['approval_batch_no'] == s.PREFIX + '-UNMAPPED' for m in data['invoice-mappings']):
        raise RuntimeError('Enrichment already ran; verify rather than replay')
    contracts = {int(c['contract_code'].rsplit('-', 1)[1]): c for c in data['contracts']}
    # Preserve an actual old-price line/segment, with non-overlapping version dates.
    c5 = contracts[5]
    old_version = next(v for v in data['contract-versions'] if v['contract'] == c5['id'] and v['version_code'] == 'V1')
    current_line = next(l for l in data['contract-lines'] if l['contract'] == c5['id'])
    s.patch('contract-lines', current_line, valid_from='2026-07-01')
    old_line = s.create('contract-lines', contract=c5['id'], contract_version=old_version['id'],
                        project=current_line['project'], product_category='idc_space', charge_item='机房空间租赁-上半年原价（历史）',
                        unit_price='9000.00', quantity='1.00', unit='月', valid_from='2026-01-01', valid_to='2026-06-30', status='terminated')
    old_rule = s.create('billing-rules', contract_line=old_line['id'], contract_version=old_version['id'],
                       rule_type='recurring', billing_cycle='month', billing_direction='postpay', bill_generation_day=1,
                       proration_rule='full_month', rounding_precision='2', status='approved', is_active=False)
    s.create('billing-segments', contract_line=old_line['id'], billing_rule=old_rule['id'], segment_start='2026-01-01',
             segment_end='2026-06-30', unit_price='9000.00', quantity='1.00', amount='54000.00', change_trigger='normal',
             billing_rule_snapshot={'demo': True, 'unit_price': '9000.00', 'months': 6, 'version': 'V1'})
    s.patch('contracts', c5, total_amount='114000.00')
    for n in (16, 19):
        for line in [l for l in data['contract-lines'] if l['contract'] == contracts[n]['id']]:
            s.patch('contract-lines', line, valid_from='2026-07-01')
    s.patch('contracts', contracts[19], total_amount='100000.00')
    # Stop the suspended service's scheduled line on the historical service boundary.
    for line in [l for l in data['contract-lines'] if l['contract'] == contracts[6]['id']]:
        s.patch('contract-lines', line, valid_to='2026-08-31')
    # Group the hybrid IDC contract's charges into one bill per accounting month.
    c18 = contracts[18]
    for line in [l for l in data['contract-lines'] if l['contract'] == c18['id']]:
        rule = next(r for r in data['billing-rules'] if r['contract_line'] == line['id'])
        if rule['rule_type'] != 'recurring':
            s.create('trigger-records', billing_rule=rule['id'], trigger_event=rule['trigger_event'],
                     actual_trigger_date='2026-07-01', status='confirmed', source_system='SAMPLE_DATA',
                     external_id=f'{s.PREFIX}-IDC-JULY-{line["id"]}', notes='演示IDC分批交付：七月批次，八月另有后续批次')
            july = next(r for r in data['receivable-lines'] if r['contract_line'] == line['id'] and r['start_date'] == '2026-07-01')
            s.patch('receivable-lines', july, receivable_date='2026-07-01', due_date='2026-07-31')
            bill = next(b for b in data['receivable-bills'] if b['id'] == july['bill'])
            s.patch('receivable-bills', bill, receivable_date='2026-07-01', due_date='2026-07-31')
    groups = defaultdict(list)
    for bill in data['receivable-bills']:
        if bill['contract'] == c18['id']:
            groups[bill['billing_period']].append(bill)
    for period, bills in groups.items():
        target = bills[0]
        ids = {b['id'] for b in bills}
        for line in data['receivable-lines']:
            if line['bill'] in ids and line['bill'] != target['id']:
                s.patch('receivable-lines', line, bill=target['id'])
        totals = {f: s.money(sum(Decimal(str(b[f])) for b in bills)) for f in [
            'amount', 'adjusted_amount', 'net_amount', 'invoiced_amount', 'receipted_amount']}
        s.patch('receivable-bills', target, **totals, receivable_date=min(b['receivable_date'] for b in bills),
                due_date=min(b['due_date'] for b in bills))
        for obsolete in bills[1:]:
            s.api('receivable-bills', 'DELETE', pk=obsolete['id'])
    # One receipt settles multiple receivables; another receivable has two receipts.
    ids18 = {r['id'] for r in data['receivable-lines'] if any(r['bill'] == b['id'] for b in data['receivable-bills'] if b['contract'] == c18['id'])}
    allocations = [a for a in data['receipt-allocations'] if a['receivable_line'] in ids18]
    receipts = [r for r in data['receipts'] if r['id'] in {a['receipt'] for a in allocations}]
    keeper = receipts[0]
    s.patch('receipts', keeper, amount=s.money(sum(Decimal(str(r['amount'])) for r in receipts)))
    for allocation in allocations:
        if allocation['receipt'] != keeper['id']:
            s.patch('receipt-allocations', allocation, receipt=keeper['id'])
    for receipt in receipts[1:]:
        s.api('receipts', 'DELETE', pk=receipt['id'])
    selected = allocations[0]
    split_amount = Decimal(str(selected['allocated_amount'])) / 2
    s.patch('receipt-allocations', selected, allocated_amount=s.money(split_amount))
    latest_keeper = s.api('receipts', pk=keeper['id'])
    # The remaining half is a second bank transfer, preserving total cash received.
    s.patch('receipts', latest_keeper, amount=s.money(Decimal(str(latest_keeper['amount'])) - split_amount), unallocated_amount='0.00', status='fully_allocated')
    split_receipt = s.create('receipts', customer=c18['customer'], receipt_date='2026-09-16', amount=s.money(split_amount),
                            allocated_total='0.00', unallocated_amount=s.money(split_amount), bank_flow_no=s.PREFIX+'-SPLIT-RECEIPT',
                            payer_name=c18['customer_party'], source_system='SAMPLE_DATA', status='unmatched', sync_status='synced')
    s.create('receipt-allocations', receipt=split_receipt['id'], receivable_line=selected['receivable_line'],
             invoice_mapping=selected['invoice_mapping'], allocated_amount=s.money(split_amount), allocation_type='direct_receipt',
             status='active', operator='演示财务', approval_batch_no=s.PREFIX+'-SPLIT-ALLOC')
    # One invoice line maps to two receivables, alongside split invoices on each.
    maps18 = [m for m in data['invoice-mappings'] if m['receivable_line'] in ids18]
    map_a = maps18[0]
    map_b = next(m for m in maps18 if m['receivable_line'] != map_a['receivable_line'])
    il_a = next(r for r in data['invoice-lines'] if r['id'] == map_a['invoice_line'])
    il_b = next(r for r in data['invoice-lines'] if r['id'] == map_b['invoice_line'])
    inv_a = next(r for r in data['invoices'] if r['id'] == il_a['invoice'])
    merged_amount = s.money(Decimal(str(il_a['amount'])) + Decimal(str(il_b['amount'])))
    s.patch('invoice-lines', il_a, amount=merged_amount, item_name='IDC组合服务合并开票（跨收费项映射）')
    s.patch('invoices', inv_a, amount=merged_amount)
    s.patch('invoice-mappings', map_b, invoice_line=il_a['id'])
    s.api('invoice-lines', 'DELETE', pk=il_b['id'])
    s.api('invoices', 'DELETE', pk=il_b['invoice'])
    # Keep examples of canceled allocation, unmapped invoice, and pending/canceled adjustments.
    mapping = next(m for m in data['invoice-mappings'] if m['id'] == selected['invoice_mapping'])
    s.create('invoice-mappings', receivable_line=mapping['receivable_line'], invoice_line=mapping['invoice_line'],
             mapped_amount='1000.00', status='unmapped', operator='演示财务', approval_batch_no=s.PREFIX+'-UNMAPPED')
    s.create('receipt-allocations', receipt=split_receipt['id'], receivable_line=mapping['receivable_line'],
             invoice_mapping=mapping['id'], allocated_amount='1000.00', allocation_type='direct_receipt',
             status='canceled', operator='演示财务', approval_batch_no=s.PREFIX+'-CANCELED-ALLOC')
    for status in ('draft', 'canceled'):
        s.create('adjustment-records', receivable_line=mapping['receivable_line'], adjustment_type='discount',
                 adjustment_date='2026-09-20', amount='-500.00', reason=f'演示{status}折扣申请，不影响已确认应收净额',
                 source_system='SAMPLE_DATA', status=status)
    for status in ('draft', 'canceled'):
        s.create('receivable-bills', bill_code=s.PREFIX+'-BILL-'+status.upper(), customer=c18['customer'], contract=c18['id'],
                 project=next(b['project'] for b in data['receivable-bills'] if b['contract'] == c18['id']),
                 billing_period='2026-10', receivable_date='2026-10-01', due_date='2026-10-31', amount='0.00',
                 adjusted_amount='0.00', net_amount='0.00', invoiced_amount='0.00', receipted_amount='0.00',
                 confirm_status=status, invoice_status='uninvoiced', receipt_status='unpaid', ageing_status='not_due', risk_status='normal')
    # Exercise legacy plan lifecycle without inventing receivables for unconfirmed events.
    for n, status in [(15, 'draft'), (16, 'canceled'), (10, 'closed')]:
        line = next(l for l in data['contract-lines'] if l['contract'] == contracts[n]['id'])
        rule = next(r for r in data['billing-rules'] if r['contract_line'] == line['id'])
        plan = s.create('receivable-plans', plan_code=f'{s.PREFIX}-PLAN-{status}', contract=contracts[n]['id'],
                        contract_line=line['id'], billing_rule=rule['id'], charge_item=line['charge_item'], status=status)
        s.create('receivable-plan-versions', plan=plan['id'], version_no=1, trigger_type='fixed_date', planned_date='2026-08-01',
                 planned_amount='20000.00', effective_from='2026-01-01', is_current=True, change_reason=f'演示历史计划：{status}')
    s.verify()


if __name__ == '__main__':
    main()
