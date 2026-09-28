"""Align imported demo facts with the application's generation keys and units."""
from decimal import Decimal

import replace_revenue_demo_data as s


def main():
    data = {m: s.all_rows(m) for m in s.MODELS}
    contracts = {int(c['contract_code'].rsplit('-', 1)[1]): c for c in data['contracts']}
    c18 = contracts[18]
    if any(o['order_code'] == s.PREFIX+'-IDC-JULY' for o in data['orders']):
        raise RuntimeError('Finalization already ran; verify instead of replaying')
    # Prices are per billing cycle in the production generation implementation.
    for n, price, unit in [(2, '30000.00', '季'), (3, '120000.00', '年')]:
        line = next(l for l in data['contract-lines'] if l['contract'] == contracts[n]['id'])
        s.patch('contract-lines', line, unit_price=price, unit=unit)
        for segment in [b for b in data['billing-segments'] if b['contract_line'] == line['id']]:
            s.patch('billing-segments', segment, unit_price=price,
                    billing_rule_snapshot={'demo': True, 'cycle_price': price, 'unit': unit, 'quantity': '1.00'})
    project_id = next(l['project'] for l in data['contract-lines'] if l['contract'] == c18['id'])
    order_args = dict(contract=c18['id'], project=project_id, source_system='SAMPLE_DATA')
    july_order = s.create('orders', **order_args, order_code=s.PREFIX+'-IDC-JULY', name='IDC七月批次交付与验收',
                          amount='40000.00', start_date='2026-07-01', end_date='2026-07-31', status='completed')
    august_order = s.create('orders', **order_args, order_code=s.PREFIX+'-IDC-AUGUST', name='IDC八月批次交付与验收',
                            amount='40000.00', start_date='2026-08-01', end_date='2026-08-31', status='completed')
    recurring_order = s.create('orders', **order_args, order_code=s.PREFIX+'-IDC-RECURRING', name='IDC年度租用服务',
                               amount='120000.00', start_date='2026-01-01', end_date='2026-12-31', status='executing')
    for line in [l for l in data['contract-lines'] if l['contract'] == c18['id']]:
        rule = next(r for r in data['billing-rules'] if r['contract_line'] == line['id'])
        if rule['rule_type'] == 'recurring':
            s.patch('contract-lines', line, revenue_order=recurring_order['id'])
            continue
        copy_fields = {k: line[k] for k in ['contract', 'contract_version', 'project', 'product_category', 'unit_price', 'quantity', 'unit']}
        july_line = s.create('contract-lines', **copy_fields, charge_item=line['charge_item']+'（七月批次）',
                             revenue_order=july_order['id'], valid_from='2026-07-01', valid_to='2026-07-31', status='active')
        rule_fields = {k: rule[k] for k in ['contract_version', 'rule_type', 'trigger_event', 'trigger_offset_days', 'proration_rule', 'rounding_precision', 'is_active', 'status']}
        july_rule = s.create('billing-rules', contract_line=july_line['id'], **rule_fields)
        trigger = next(t for t in data['trigger-records'] if t['billing_rule'] == rule['id'] and t['actual_trigger_date'] == '2026-07-01')
        s.patch('trigger-records', trigger, billing_rule=july_rule['id'])
        for row in [r for r in data['receivable-lines'] if r['contract_line'] == line['id'] and r['start_date'] == '2026-07-01']:
            s.patch('receivable-lines', row, contract_line=july_line['id'], billing_rule=july_rule['id'])
        for row in [r for r in data['billing-segments'] if r['contract_line'] == line['id'] and r['segment_start'] == '2026-07-01']:
            s.patch('billing-segments', row, contract_line=july_line['id'], billing_rule=july_rule['id'],
                    billing_rule_snapshot={**rule_fields, 'contract_line': july_line['id'], 'demo': True})
        s.patch('contract-lines', line, charge_item=line['charge_item']+'（八月批次）',
                revenue_order=august_order['id'], valid_from='2026-08-01', valid_to='2026-08-31')
    s.patch('contracts', c18, total_amount='200000.00',
            sync_log='虚构演示：年度租用12万元，七月、八月两批交付验收各4万元；合并账单、跨应收映射和分次回款。')
    # Inactive facts remain historical; every active stage rule has one confirmed date.
    data = {m: s.all_rows(m) for m in s.MODELS}
    rules = {r['id']: r for r in data['billing-rules']}
    for row in data['receivable-lines']:
        rule = rules[row['billing_rule']]
        if rule['rule_type'] == 'recurring':
            key = f'{row["contract_line"]}-{rule["id"]}-{row["start_date"][:7]}-{row["start_date"].replace("-", "")}-{row["end_date"].replace("-", "")}'
            fields = {'idempotent_key': key}
        else:
            facts = [t for t in data['trigger-records'] if t['billing_rule'] == rule['id'] and t['status'] == 'confirmed']
            if len(facts) != 1:
                raise RuntimeError(f'Rule {rule["id"]} must have one confirmed trigger')
            key = f'{rule["rule_type"]}-{row["contract_line"]}-{rule["id"]}-{rule["trigger_event"]}-{facts[0]["actual_trigger_date"].replace("-", "")}'
            fields = dict(idempotent_key=key, start_date=row['receivable_date'], end_date=row['receivable_date'])
        s.patch('receivable-lines', row, **fields)
    s.verify()


if __name__ == '__main__':
    main()
