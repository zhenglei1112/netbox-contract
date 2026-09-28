"""Replace revenue-only demo data through NetBox's validated REST API.

NETBOX_DEMO_AUTH holds the full temporary Authorization header. No credentials
are written to disk. Default execution only inventories and backs up records.
--apply performs the explicitly requested replacement; --verify only audits it.
"""
import argparse
import json
import os
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = 'http://192.168.30.178/api/plugins/contracts/'
PREFIX = 'DEMO-20260921'
OUT = Path(__file__).resolve().parents[1] / 'artifacts' / 'revenue-demo-20260921'
MODELS = ['customers', 'projects', 'contracts', 'contract-projects', 'orders',
          'contract-versions', 'contract-lines', 'billing-rules', 'billing-segments',
          'receivable-plans', 'receivable-plan-versions', 'trigger-records',
          'adjustment-records', 'receivable-bills', 'receivable-lines', 'invoices',
          'invoice-lines', 'invoice-mappings', 'receipts', 'receipt-allocations', 'sync-logs']
DELETE_ORDER = ['sync-logs', 'receipt-allocations', 'invoice-mappings',
                'adjustment-records', 'trigger-records', 'invoice-lines', 'invoices',
                'receipts', 'receivable-lines', 'receivable-bills',
                'receivable-plan-versions', 'receivable-plans', 'billing-segments',
                'billing-rules', 'contract-lines', 'orders', 'contract-versions',
                'contract-projects', 'contracts', 'projects', 'customers']


def api(model, method='GET', payload=None, pk=None):
    url = BASE + 'revenue-' + model + '/' + (f'{pk}/' if pk else '')
    body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = Request(url, data=body, method=method, headers={
        'Authorization': os.environ['NETBOX_DEMO_AUTH'],
        'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with urlopen(req, timeout=60) as response:
            raw = response.read()
            return json.loads(raw) if raw else None
    except HTTPError as exc:
        raise RuntimeError(f'{method} {model}/{pk or ""}: {exc.code} {exc.read().decode()}') from None


def all_rows(model):
    result = api(model)
    rows = result['results']
    while result['next']:
        req = Request(result['next'], headers={'Authorization': os.environ['NETBOX_DEMO_AUTH']})
        with urlopen(req, timeout=60) as response:
            result = json.load(response)
        rows.extend(result['results'])
    return rows


def money(value):
    return str(Decimal(str(value)).quantize(Decimal('0.01')))


def save_json(name, value):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


CREATED = {model: [] for model in MODELS}


def create(model, **fields):
    row = api(model, 'POST', fields)
    CREATED[model].append(row)
    with (OUT / 'operations.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'action': 'create', 'model': model, 'id': row['id'],
                                 'fields': fields}, ensure_ascii=False) + '\n')
    return row


def patch(model, row, **fields):
    result = api(model, 'PATCH', fields, row['id'])
    row.update(result)
    return row


# name, type, state, category, collection scenario
SCENARIOS = [
    ('园区光纤月租', 'recurring', 'effective', 'fiber', 'paid'),
    ('数据中心机柜季租', 'recurring', 'effective', 'rack', 'paid'),
    ('骨干管道年度租赁', 'recurring', 'effective', 'pipe', 'advance'),
    ('企业电路月中开通', 'recurring', 'effective', 'circuit', 'not_due'),
    ('机房空间租赁调价', 'recurring', 'changing', 'idc_space', 'partial'),
    ('运维服务暂停', 'recurring', 'suspended', 'maintenance', 'bad_debt'),
    ('园区工程三阶段交付', 'milestone', 'effective', 'construction', 'partial'),
    ('网络改造待验收', 'milestone', 'effective', 'construction', 'pending'),
    ('综合布线部分验收', 'milestone', 'effective', 'construction', 'partial'),
    ('机房建设结项', 'milestone', 'archived', 'construction', 'paid'),
    ('城域网络年度框架', 'framework', 'effective', 'fiber', 'partial'),
    ('资源服务框架草稿', 'framework', 'draft', 'other', 'draft'),
    ('园区扩容框架', 'framework', 'effective', 'rack', 'unpaid'),
    ('机柜扩容订单', 'order', 'effective', 'rack', 'paid'),
    ('专线开通订单审批', 'order', 'approving', 'circuit', 'draft'),
    ('应急施工终止订单', 'order', 'terminated', 'construction', 'refund'),
    ('建设加运维服务', 'hybrid', 'effective', 'maintenance', 'paid'),
    ('IDC组合服务', 'hybrid', 'effective', 'idc_space', 'split'),
    ('服务续期与补充协议', 'hybrid', 'effective', 'maintenance', 'partial'),
    ('服务质量争议处理', 'hybrid', 'effective', 'maintenance', 'adjustment'),
]


def seed():
    customer_types = ['enterprise', 'operator', 'integrator', 'internal', 'enterprise', 'operator']
    customers = [create('customers', name=f'演示客户-{name}', short_name=name,
                        usci=f'DEMO20260921{i:06d}', customer_type=customer_types[i],
                        sales_owner='演示销售', business_owner='演示商务', is_risk=i == 5,
                        finance_code=f'{PREFIX}-CUS-{i+1:02d}',
                        address_phone='虚构演示资料，不用于实际交易')
                 for i, name in enumerate(['东方数科', '华北云网', '长江集成', '园区智联', '海岳数据', '星河通信'])]
    project_types = ['fiber', 'rack', 'pipe', 'composite', 'idc', 'composite']
    projects = [create('projects', name=f'演示项目-{c["short_name"]}通信服务', customer=c['id'],
                       project_manager='演示项目经理', sales_owner='演示销售', business_owner='演示商务',
                       project_type=project_types[i], status='operating') for i, c in enumerate(customers)]
    extra = create('projects', name='演示项目-海岳异地扩容', customer=customers[4]['id'],
                   project_manager='演示项目经理', sales_owner='演示销售', business_owner='演示商务',
                   project_type='composite', status='executing')
    for n, (name, kind, state, category, situation) in enumerate(SCENARIOS, 1):
        customer = customers[(n - 1) % 6]
        project = projects[(n - 1) % 6]
        start = '2026-01-01'
        end = '2026-12-31'
        if n == 4:
            start = '2026-09-16'
        if n == 10:
            end = '2026-08-31'
        if n == 16:
            end = '2026-08-31'
        contract = create('contracts', contract_code=f'{PREFIX}-CON-{n:03d}',
                          name=f'【演示】{name}合同', customer=customer['id'], contract_type=kind,
                          our_party='演示通信服务有限公司', customer_party=customer['name'],
                          sign_date='2025-12-20', start_date=start, end_date=end,
                          total_amount=None if kind == 'framework' else '120000.00',
                          is_framework=kind == 'framework', status=state,
                          sales_owner='演示销售', business_owner='演示商务', source_system='SAMPLE_DATA',
                          external_id=f'{PREFIX}-EXT-{n:03d}', sync_status='synced',
                          sync_log=f'虚构演示数据；场景：{name}；统计基准日2026-09-21')
        create('contract-projects', contract=contract['id'], project=project['id'])
        if n == 11:
            create('contract-projects', contract=contract['id'], project=extra['id'])
        version = create('contract-versions', contract=contract['id'], version_code='V1',
                         change_type='original', start_date=start, end_date=end,
                         status='draft' if state == 'draft' else 'pending' if state == 'approving' else 'effective')
        if n in (5, 16, 19):
            patch('contract-versions', version, status='approved', end_date='2026-06-30')
            change = {5: 'repricing', 16: 'termination', 19: 'supplement'}[n]
            version = create('contract-versions', contract=contract['id'], version_code='V2',
                             change_type=change, start_date='2026-07-01', end_date=end, status='effective')
            if n == 19:
                create('contract-versions', contract=contract['id'], version_code='V3',
                       change_type='extension', start_date='2027-01-01', end_date='2027-12-31', status='pending')
        orders = []
        if kind in ('framework', 'order') and n != 12:
            statuses = ['executing', 'completed', 'not_started', 'suspended', 'cancelled', 'draft'] if n == 13 else ['completed', 'executing'] if n == 11 else ['draft' if n == 15 else 'cancelled' if n == 16 else 'completed']
            for j, status in enumerate(statuses, 1):
                order_project = extra if n == 11 and j == 2 else project
                orders.append(create('orders', order_code=f'{PREFIX}-ORD-{n:03d}-{j}',
                                     contract=contract['id'], project=order_project['id'], name=f'演示{name}工单{j}',
                                     amount='20000.00', start_date=start, end_date=end, status=status,
                                     source_system='SAMPLE_DATA'))
        if n == 12:
            print(f'Created contract {n}/20: {name}', flush=True)
            continue
        rule_kinds = ['recurring'] if kind == 'recurring' else ['milestone'] * 3 if kind == 'milestone' else ['one_time']
        if kind == 'hybrid':
            rule_kinds = ['one_time', 'milestone', 'recurring']
        if n in (11, 13):
            rule_kinds = ['one_time'] * (2 if n == 11 else 6)
        if n == 20:
            rule_kinds = ['one_time', 'milestone', 'recurring', 'recurring', 'recurring', 'recurring']
        contract_lines = []
        for j, rule_kind in enumerate(rule_kinds, 1):
            order = orders[j-1] if orders and j <= len(orders) else None
            lp = extra if order and order['project'] == extra['id'] else project
            draft = situation == 'draft' or (n == 13 and j == 6)
            line_state = 'draft' if draft else 'suspended' if n == 6 or (n == 13 and j == 4) else 'terminated' if n == 16 or (n == 13 and j == 5) else 'active'
            price = Decimal('10000') if rule_kind == 'recurring' else Decimal('20000')
            if n == 4:
                price = Decimal('12000')
            label = '月租服务费' if rule_kind == 'recurring' else f'第{j}阶段验收费' if rule_kind == 'milestone' else '安装交付费'
            line = create('contract-lines', contract=contract['id'], contract_version=version['id'], project=lp['id'],
                          revenue_order=order['id'] if order else None,
                          product_category=category, charge_item=f'{name}-{label}-{j}', unit_price=money(price),
                          quantity='1.00', unit='月' if rule_kind == 'recurring' else '项',
                          valid_from=start, valid_to=end, status=line_state)
            contract_lines.append(line)
            cycle = 'quarter' if n == 2 else 'year' if n == 3 else 'month'
            event = ['activation', 'delivery', 'acceptance'][j-1] if n == 7 else 'acceptance' if rule_kind == 'milestone' else 'activation' if n == 17 else 'delivery'
            rule_fields = dict(contract_line=line['id'], contract_version=version['id'], rule_type=rule_kind,
                               proration_rule='actual_days' if n == 4 else 'full_month' if rule_kind == 'recurring' else 'none',
                               rounding_precision='2', is_active=line_state == 'active', status='draft' if draft else 'effective')
            if rule_kind == 'recurring':
                rule_fields.update(billing_cycle=cycle, billing_direction='prepay' if n in (2, 3) else 'postpay', bill_generation_day=1)
            else:
                rule_fields.update(trigger_event=event, trigger_offset_days=7 if n in (7, 9) else 0)
            rule = create('billing-rules', **rule_fields)
            plan = None
            if n == 19:
                plan = create('receivable-plans', plan_code=f'{PREFIX}-PLAN-{j}', contract=contract['id'],
                              contract_line=line['id'], billing_rule=rule['id'], charge_item=line['charge_item'], status='effective')
                trigger_type = ['fixed_date', 'trigger_offset', 'estimated_date'][j-1]
                pv_fields = dict(plan=plan['id'], version_no=1, trigger_type=trigger_type,
                                 planned_amount=money(price), effective_from='2026-01-01', is_current=False,
                                 change_reason='演示历史计划原版本')
                if trigger_type == 'trigger_offset':
                    pv_fields.update(trigger_event=event, offset_days=7)
                else:
                    pv_fields.update(planned_date='2026-08-15')
                create('receivable-plan-versions', **pv_fields)
                pv_fields.update(version_no=2, effective_from='2026-07-01', is_current=True, change_reason='演示补充协议调整后的计划')
                create('receivable-plan-versions', **pv_fields)
            if rule_kind != 'recurring' and not draft:
                trigger_state = 'pending' if n == 8 or (n == 9 and j == 3) or (n == 13 and j == 3) else 'canceled' if n == 13 and j == 5 else 'confirmed'
                create('trigger-records', billing_rule=rule['id'], trigger_event=event,
                       actual_trigger_date='2026-08-01', status=trigger_state, source_system='SAMPLE_DATA',
                       external_id=f'{PREFIX}-TRG-{n}-{j}', notes='虚构演示业务事件')
            else:
                trigger_state = 'confirmed'
            if draft or trigger_state != 'confirmed' or (n == 13 and j >= 3):
                continue
            periods = [('2026-08-01', '2026-08-31')]
            if n == 1 or n == 18:
                periods = [('2026-07-01', '2026-07-31'), ('2026-08-01', '2026-08-31')]
            if n == 2:
                periods = [('2026-07-01', '2026-09-30')]
            if n == 3:
                periods = [('2026-01-01', '2026-12-31')]
            if n == 4:
                periods = [('2026-09-16', '2026-09-30')]
            for p, (period_start, period_end) in enumerate(periods, 1):
                gross = price * (3 if n == 2 else 12 if n == 3 else Decimal('0.5') if n == 4 else 1)
                adjustment = -Decimal('1000') if n in (16, 20) else Decimal('0')
                net = gross + adjustment
                inv_fraction = Decimal('0.5') if situation == 'partial' else Decimal('0') if situation in ('not_due', 'unpaid', 'bad_debt', 'adjustment', 'refund') else Decimal('1')
                paid_fraction = Decimal('0.25') if situation == 'partial' else Decimal('0') if inv_fraction == 0 else Decimal('1')
                invoiced = net * inv_fraction
                paid = net * paid_fraction
                receivable_date = '2026-09-30' if n == 4 else '2026-07-01' if n == 2 else '2026-01-01' if n == 3 else '2026-08-08' if n in (7,9) else period_end if rule_kind == 'recurring' else '2026-08-01'
                due = (date.fromisoformat(receivable_date) + timedelta(days=30)).isoformat()
                risk = 'bad_debt' if situation == 'bad_debt' else 'waived' if n == 20 and j == 5 else 'normal'
                bill = create('receivable-bills', bill_code=f'{PREFIX}-BILL-{n:03d}-{j}-{p}',
                              customer=customer['id'], contract=contract['id'], project=lp['id'],
                              billing_period=period_start[:7], receivable_date=receivable_date, due_date=due,
                              amount=money(gross), adjusted_amount=money(adjustment), net_amount=money(net),
                              invoiced_amount=money(invoiced), receipted_amount=money(paid), confirm_status='confirmed',
                              invoice_status='uninvoiced' if invoiced == 0 else 'fully_invoiced' if invoiced == net else 'partially_invoiced',
                              receipt_status='unpaid' if paid == 0 else 'fully_paid' if paid == net else 'partially_paid',
                              ageing_status='overdue' if due < '2026-09-21' and paid < net else 'not_due', risk_status=risk)
                rl = create('receivable-lines', bill=bill['id'], contract_line=line['id'], billing_rule=rule['id'],
                            receivable_plan=plan['id'] if plan else None, start_date=period_start, end_date=period_end,
                            receivable_date=receivable_date, due_date=due, amount=money(gross),
                            adjusted_amount=money(adjustment), net_amount=money(net), risk_status=risk,
                            idempotent_key=f'{PREFIX}-RL-{n}-{j}-{p}')
                create('billing-segments', contract_line=line['id'], billing_rule=rule['id'], segment_start=period_start,
                       segment_end=period_end, unit_price=money(price), quantity='1.00', amount=money(gross),
                       change_trigger='price_change' if n == 5 else 'contract_change' if n == 19 else 'normal',
                       billing_rule_snapshot={**rule_fields, 'demo': True, 'base_months': 3 if n == 2 else 12 if n == 3 else 1,
                                              'proration': '15/30' if n == 4 else '1'})
                if adjustment:
                    adjustment_type = 'refund' if n == 16 else ['sla_deduction', 'delay_compensation', 'discount', 'refund', 'write_off', 'other'][j-1]
                    create('adjustment-records', receivable_line=rl['id'], adjustment_type=adjustment_type,
                           adjustment_date='2026-08-31', amount=money(adjustment), reason=f'演示{name}：{adjustment_type}',
                           source_system='SAMPLE_DATA', status='confirmed')
                mappings = []
                for part in range(2 if situation == 'split' else 1):
                    if not invoiced:
                        break
                    invoice_amount = invoiced / (2 if situation == 'split' else 1)
                    inv = create('invoices', invoice_code=f'{PREFIX}-INV-{n}-{j}-{p}-{part}', customer=customer['id'],
                                 invoice_type='paper' if n == 10 else 'electronic', invoice_date=max(receivable_date, '2026-08-01'),
                                 amount=money(invoice_amount), source_system='SAMPLE_DATA', sync_status='synced')
                    il = create('invoice-lines', invoice=inv['id'], line_no=1, item_name=line['charge_item'], amount=money(invoice_amount))
                    mappings.append(create('invoice-mappings', receivable_line=rl['id'], invoice_line=il['id'],
                                           mapped_amount=money(invoice_amount), status='active', operator='演示财务',
                                           approval_batch_no=f'{PREFIX}-MAP-{n}-{j}-{p}-{part}'))
                if paid:
                    receipt_amount = paid + (Decimal('5000') if situation == 'advance' else Decimal('0'))
                    receipt = create('receipts', customer=customer['id'], receipt_date='2026-09-15', amount=money(receipt_amount),
                                     allocated_total='0.00', unallocated_amount=money(receipt_amount),
                                     bank_flow_no=f'{PREFIX}-RCPT-{n}-{j}-{p}', payer_name=customer['name'],
                                     source_system='SAMPLE_DATA', sync_status='synced', status='unmatched')
                    for mapping in mappings:
                        create('receipt-allocations', receipt=receipt['id'], receivable_line=rl['id'], invoice_mapping=mapping['id'],
                               allocated_amount=money(paid / len(mappings)), allocation_type='direct_receipt', status='active',
                               operator='演示财务', approval_batch_no=f'{PREFIX}-ALLOC-{mapping["id"]}')
        # Match stated contract value to the line schedule, except unpriced frameworks.
        if kind != 'framework':
            total = sum(Decimal(str(l['unit_price'])) * (Decimal('3.5') if n == 4 else 8 if n == 6 else 12)
                        if l['unit'] == '月' else Decimal(str(l['unit_price'])) for l in contract_lines)
            patch('contracts', contract, total_amount=money(total))
        print(f'Created contract {n}/20: {name}', flush=True)
    create('receipts', customer=customers[0]['id'], receipt_date='2026-09-20', amount='5000.00',
           allocated_total='0.00', unallocated_amount='5000.00', bank_flow_no=f'{PREFIX}-UNMATCHED',
           payer_name=customers[0]['name'], source_system='SAMPLE_DATA', status='unmatched', sync_status='pending')
    for i, state in enumerate(['success', 'failed', 'pending', 'synced']):
        create('sync-logs', source_system='SAMPLE_DATA', entity_type='RevenueContract',
               entity_id=str(CREATED['contracts'][i]['id']), external_id=f'{PREFIX}-SYNC-{i}',
               sync_direction='INBOUND' if i % 2 == 0 else 'OUTBOUND', sync_status=state,
               request_payload={'demo': True, 'no_external_request': True},
               response_payload={'demo_status': state}, error_message='演示：外部系统超时，等待重试' if state == 'failed' else '')
    for project in CREATED['projects']:
        bills = [b for b in CREATED['receivable-bills'] if b['project'] == project['id']]
        patch('projects', project, **{field: money(sum(Decimal(str(b[source])) for b in bills)) for field, source in [
            ('accumulated_receivable', 'net_amount'), ('accumulated_invoice', 'invoiced_amount'), ('accumulated_receipt', 'receipted_amount')]})


def verify():
    data = {m: all_rows(m) for m in MODELS}
    errors = []
    def check(condition, message):
        if not condition:
            errors.append(message)
    def dec(row, key):
        return Decimal(str(row[key]))
    def total(rows, key):
        return sum((dec(r, key) for r in rows), Decimal('0'))
    check(len(data['contracts']) == 20, 'Contract count must be 20')
    check(len({r['contract_type'] for r in data['contracts']}) == 5, 'All five contract types required')
    check(all(data[m] for m in MODELS), 'All 21 models must have records')
    check(all(r['contract_code'].startswith(PREFIX) for r in data['contracts']), 'Old contracts remain')
    for bill in data['receivable-bills']:
        lines = [r for r in data['receivable-lines'] if r['bill'] == bill['id']]
        for field in ['amount', 'adjusted_amount', 'net_amount']:
            check(dec(bill, field) == total(lines, field), f'Bill {bill["id"]} {field} mismatch')
        ids = {r['id'] for r in lines}
        mappings = [r for r in data['invoice-mappings'] if r['receivable_line'] in ids and r['status'] == 'active']
        allocations = [r for r in data['receipt-allocations'] if r['receivable_line'] in ids and r['status'] == 'active']
        check(dec(bill, 'invoiced_amount') == total(mappings, 'mapped_amount'), f'Bill {bill["id"]} invoice mismatch')
        check(dec(bill, 'receipted_amount') == total(allocations, 'allocated_amount'), f'Bill {bill["id"]} receipt mismatch')
    for line in data['receivable-lines']:
        check(dec(line, 'net_amount') == dec(line, 'amount') + dec(line, 'adjusted_amount'), f'Line {line["id"]} net mismatch')
        for model, amount_field in [('invoice-mappings', 'mapped_amount'), ('receipt-allocations', 'allocated_amount')]:
            linked = [r for r in data[model] if r['receivable_line'] == line['id'] and r['status'] == 'active']
            check(total(linked, amount_field) <= dec(line, 'net_amount'), f'Line {line["id"]} overallocated')
    for inv in data['invoices']:
        check(dec(inv, 'amount') == total([r for r in data['invoice-lines'] if r['invoice'] == inv['id']], 'amount'), f'Invoice {inv["id"]} mismatch')
    for r in data['receipts']:
        allocated = total([a for a in data['receipt-allocations'] if a['receipt'] == r['id'] and a['status'] == 'active'], 'allocated_amount')
        check(dec(r, 'allocated_total') == allocated and dec(r, 'amount') == allocated + dec(r, 'unallocated_amount'), f'Receipt {r["id"]} mismatch')
        expected = 'unmatched' if allocated == 0 else 'fully_allocated' if allocated == dec(r, 'amount') else 'partially_allocated'
        check(r['status'] == expected, f'Receipt {r["id"]} status mismatch')
    lookup = {m: {r['id']: r for r in rows} for m, rows in data.items()}
    for line in data['contract-lines']:
        contract = lookup['contracts'][line['contract']]
        version = lookup['contract-versions'][line['contract_version']]
        project = lookup['projects'][line['project']]
        check(version['contract'] == contract['id'] and project['customer'] == contract['customer'], f'Contract line {line["id"]} references mismatch')
        check(line['valid_from'] >= version['start_date'], f'Contract line {line["id"]} predates version')
        if line['revenue_order']:
            order = lookup['orders'][line['revenue_order']]
            check(order['contract'] == contract['id'] and order['project'] == project['id'], f'Contract line {line["id"]} order mismatch')
    for rule in data['billing-rules']:
        line = lookup['contract-lines'][rule['contract_line']]
        version = lookup['contract-versions'][rule['contract_version']]
        check(version['contract'] == line['contract'], f'Rule {rule["id"]} version mismatch')
    for line in data['receivable-lines']:
        bill = lookup['receivable-bills'][line['bill']]
        cl = lookup['contract-lines'][line['contract_line']]
        rule = lookup['billing-rules'][line['billing_rule']]
        check(cl['contract'] == bill['contract'] and cl['project'] == bill['project'] and rule['contract_line'] == cl['id'], f'Receivable line {line["id"]} references mismatch')
        check(line['due_date'] >= line['receivable_date'], f'Receivable line {line["id"]} dates reversed')
        if rule['rule_type'] != 'recurring':
            dates = {(date.fromisoformat(t['actual_trigger_date']) + timedelta(days=rule['trigger_offset_days'])).isoformat()
                     for t in data['trigger-records'] if t['billing_rule'] == rule['id'] and t['status'] == 'confirmed'}
            check(line['receivable_date'] in dates, f'Receivable line {line["id"]} lacks matching confirmed trigger')
        adjustments = [a for a in data['adjustment-records'] if a['receivable_line'] == line['id'] and a['status'] == 'confirmed']
        check(total(adjustments, 'amount') == dec(line, 'adjusted_amount'), f'Receivable line {line["id"]} adjustment mismatch')
    for il in data['invoice-lines']:
        mapped = [m for m in data['invoice-mappings'] if m['invoice_line'] == il['id'] and m['status'] == 'active']
        check(total(mapped, 'mapped_amount') <= dec(il, 'amount'), f'Invoice line {il["id"]} overmapped')
    for mapping in data['invoice-mappings']:
        allocated = [a for a in data['receipt-allocations'] if a['invoice_mapping'] == mapping['id'] and a['status'] == 'active']
        check(total(allocated, 'allocated_amount') <= dec(mapping, 'mapped_amount'), f'Mapping {mapping["id"]} overallocated')
        bill = lookup['receivable-bills'][lookup['receivable-lines'][mapping['receivable_line']]['bill']]
        invoice = lookup['invoices'][lookup['invoice-lines'][mapping['invoice_line']]['invoice']]
        check(bill['customer'] == invoice['customer'], f'Mapping {mapping["id"]} customer mismatch')
    for allocation in data['receipt-allocations']:
        bill = lookup['receivable-bills'][lookup['receivable-lines'][allocation['receivable_line']]['bill']]
        receipt = lookup['receipts'][allocation['receipt']]
        check(bill['customer'] == receipt['customer'], f'Allocation {allocation["id"]} customer mismatch')
    for project in data['projects']:
        bills = [b for b in data['receivable-bills'] if b['project'] == project['id'] and b['confirm_status'] == 'confirmed']
        for field, source in [('accumulated_receivable', 'net_amount'), ('accumulated_invoice', 'invoiced_amount'), ('accumulated_receipt', 'receipted_amount')]:
            check(dec(project, field) == total(bills, source), f'Project {project["id"]} {field} mismatch')
    report = {'counts': {m: len(rows) for m, rows in data.items()}, 'contract_types': dict(Counter(r['contract_type'] for r in data['contracts'])), 'errors': errors}
    save_json('verification.json', report)
    save_json('created-data.json', data)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    if errors:
        raise RuntimeError('Verification failed')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--preflight', action='store_true')
    args = parser.parse_args()
    if args.preflight:
        schemas = {m: api(m, 'OPTIONS')['actions']['POST'] for m in MODELS}
        errors = []
        def fake_create(model, **fields):
            schema = schemas[model]
            for field, spec in schema.items():
                if spec.get('required') and not spec.get('read_only') and field not in fields:
                    errors.append(f'{model}: missing {field}')
            for field, value in fields.items():
                if field not in schema:
                    errors.append(f'{model}: unknown {field}')
                elif schema[field].get('choices') and value not in [c['value'] for c in schema[field]['choices']]:
                    errors.append(f'{model}: invalid {field}={value}')
            row = {'id': len(CREATED[model]) + 1, **fields}
            CREATED[model].append(row)
            return row
        def fake_patch(model, row, **fields):
            row.update(fields)
            return row
        globals()['create'] = fake_create
        globals()['patch'] = fake_patch
        seed()
        save_json('planned-data.json', CREATED)
        print(json.dumps({'planned_counts': {m: len(v) for m,v in CREATED.items()}, 'errors': errors}, ensure_ascii=False), flush=True)
        if errors:
            raise RuntimeError('Schema preflight failed')
        return
    if args.verify:
        verify()
        return
    snapshot = {m: all_rows(m) for m in MODELS}
    OUT.mkdir(parents=True, exist_ok=True)
    backup = OUT / 'before-replacement.json'
    if backup.exists() and args.apply:
        original = json.loads(backup.read_text(encoding='utf-8'))
        if {m: [r['id'] for r in v] for m, v in original.items()} != {m: [r['id'] for r in v] for m, v in snapshot.items()}:
            raise RuntimeError('Data changed since backup; inspect before any deletion')
    else:
        save_json('before-replacement.json', snapshot)
    print(json.dumps({m: len(v) for m, v in snapshot.items()}, ensure_ascii=False), flush=True)
    if not args.apply:
        return
    if any(not r['contract_code'].startswith('SAMPLE-REV') for r in snapshot['contracts']):
        raise RuntimeError('Refusing to delete contracts outside the inspected SAMPLE-REV demo set')
    for model in DELETE_ORDER:
        rows = snapshot[model]
        if rows:
            api(model, 'DELETE', [{'id': r['id']} for r in rows])
        if all_rows(model):
            raise RuntimeError(f'{model} not empty after delete')
        print(f'Cleared {model}: {len(rows)}', flush=True)
    seed()
    verify()


if __name__ == '__main__':
    main()
