"""Exercise production settlement services, forms and views on an isolated DB.

Reuses the pricing harness's NetBox model bootstrap, not a mock settlement service.
Use --postgres and PRICING_TEST_DATABASE for the PostgreSQL variant.
"""

from pathlib import Path

bootstrap = Path(__file__).with_name('check_engineering_pricing.py')
environment = {'__file__': str(bootstrap), '__name__': 'settlement_model_bootstrap'}
exec(compile(bootstrap.read_text(encoding='utf-8').split(
    'from django.db.models.signals import pre_delete')[0], str(bootstrap), 'exec'), environment)

from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models.query import QuerySet
from django.test import RequestFactory, override_settings
from django.contrib.messages.storage.fallback import FallbackStorage

from netbox_contract import models as m
from netbox_contract.services.revenue_settlement import settle, remaining
from netbox_contract.settlement_views import RevenueContractSettlementView
from netbox_contract.settlement_forms import SettlementRows


def fixture(code, amount='100', customer=None, contract=None):
    customer = contract.customer if contract else customer or m.RevenueCustomer.objects.create(name=code, usci=code)
    project = m.RevenueProject.objects.create(name=code, customer=customer)
    contract = contract or m.RevenueContract.objects.create(contract_code=code, name=code, customer=customer,
        contract_type='milestone', sign_date=date(2020, 1, 1), start_date=date(2020, 1, 1))
    item = m.RevenueContractLine.objects.create(contract=contract, contract_version=contract.versions.get(),
        project=project, charge_item=code, pricing_mode='fixed', agreed_amount=D(amount),
        valid_from=date(2020, 1, 1), status='active')
    rule = m.RevenueBillingRule.objects.create(contract_line=item, contract_version=contract.versions.get(),
        rule_type='milestone', amount_method='fixed', fixed_amount=D(amount),
        receivable_date=date(2020, 1, 1), status='effective')
    bill = m.RevenueReceivableBill.objects.create(bill_code=code, customer=customer, contract=contract,
        project=project, billing_period='2020-01', receivable_date=date(2020, 1, 1),
        due_date=date(2020, 1, 31), amount=0, net_amount=0, confirm_status='confirmed',
        invoice_status='uninvoiced', receipt_status='unpaid', ageing_status='not_due', risk_status='normal')
    line = m.RevenueReceivableLine.objects.create(bill=bill, contract_line=item, billing_rule=rule,
        start_date=date(2020, 1, 1), end_date=date(2020, 1, 1), receivable_date=date(2020, 1, 1),
        due_date=date(2020, 1, 31), amount=D(amount), net_amount=D(amount),
        idempotent_key=f'stage-line-{item.pk}-rule-{rule.pk}-dated')
    return contract, line


def invoice(contract, code, amount='100'):
    return m.RevenueInvoice(customer=contract.customer, invoice_code=code, invoice_type='electronic',
        invoice_date=date(2020, 1, 1), amount=D(amount), source_system='REVENUE_SYS')


def receipt(contract, code, amount='100'):
    return m.RevenueReceipt(customer=contract.customer, bank_flow_no=code, payer_name='客户',
        receipt_date=date(2020, 1, 1), amount=D(amount), source_system='REVENUE_SYS', status='unmatched')


def perform(contract, document, kind, token, rows, mode='new', details=None):
    return settle(contract=contract, kind=kind, mode=mode, document=document, rows=rows,
        invoice_lines=details or [{'item_name': '收费', 'amount': document.amount}],
        operator='tester', batch='APPROVAL', token=token)


def rejected(action):
    try:
        action()
    except ValidationError:
        return
    raise AssertionError('Expected rejection')


c1, line1 = fixture('ONE')
c2, line2 = fixture('TWO')
result = perform(c1, invoice(c1, 'INV-1', '120'), 'invoice', 'inv-one', [
    {'receivable_line': line1, 'new_line_no': 1, 'amount': D('60')}])
assert result['remaining'] == '60.00' and remaining(line1, 'invoice') == D('40')
assert perform(c1, invoice(c1, 'INV-1', '120'), 'invoice', 'inv-one', []) == result
assert m.RevenueInvoice.objects.filter(invoice_code='INV-1').count() == 1
assert m.RevenueInvoiceMapping.objects.count() == 1
line1.bill.refresh_from_db()
assert line1.bill.invoiced_amount == D('60') and line1.bill.invoice_status == 'partially_invoiced'
print('PASS: new invoice + details + mapping, remaining balance, bill cache and durable replay')

rejected(lambda: perform(c1, invoice(c1, 'ROLLBACK'), 'invoice', 'rollback', [
    {'receivable_line': line1, 'new_line_no': 1, 'amount': D('20')},
    {'receivable_line': line2, 'new_line_no': 1, 'amount': D('20')}]))
assert not m.RevenueInvoice.objects.filter(invoice_code='ROLLBACK').exists()
assert remaining(line1, 'invoice') == D('40')
assert not m.RevenueSettlementOperation.objects.filter(key='rollback').exists()
rejected(lambda: perform(c1, invoice(c2, 'WRONG-CUSTOMER'), 'invoice', 'wrong-customer', []))
rejected(lambda: perform(c1, invoice(c1, 'BAD-TOTAL'), 'invoice', 'bad-total', [],
    details=[{'item_name': '错额', 'amount': D('99')}]))
rejected(lambda: perform(c1, invoice(c1, 'OVER'), 'invoice', 'over', [
    {'receivable_line': line1, 'new_line_no': 1, 'amount': D('41')}]))
print('PASS: cross-contract/customer, over-limit, mismatched invoice total; all writes roll back')

rec = receipt(c1, 'FLOW-1', '150')
pay = perform(c1, rec, 'receipt', 'receipt-one', [{'receivable_line': line1, 'amount': D('35')}])
assert pay['remaining'] == '115.00' and remaining(line1, 'receipt') == D('65')
rec.refresh_from_db()
assert rec.unallocated_amount == D('115')
mapping = m.RevenueInvoiceMapping.objects.get(receivable_line=line1)
perform(c1, rec, 'receipt', 'receipt-two', [
    {'receivable_line': line1, 'invoice_mapping': mapping, 'amount': D('60')}], mode='existing')
rejected(lambda: perform(c1, rec, 'receipt', 'receipt-three', [
    {'receivable_line': line1, 'invoice_mapping': mapping, 'amount': D('1')}], mode='existing'))
assert remaining(line1, 'receipt') == D('5')
print('PASS: partial receipt, direct settlement without invoice, optional invoice attribution and mapping limit')

registered = perform(c1, receipt(c1, 'REGISTER-ONLY'), 'receipt', 'register-only', [])
assert registered['count'] == 0
assert perform(c1, receipt(c1, 'REGISTER-ONLY'), 'receipt', 'register-only', []) == registered
assert m.RevenueReceipt.objects.filter(bank_flow_no='REGISTER-ONLY').count() == 1
c3, line3 = fixture('DRAFT')
line3.bill.refresh_from_db()  # Fetch aggregate totals before saving its confirmation state.
line3.bill.confirm_status = 'draft'
type(line3.bill).objects.filter(pk=line3.bill_id).update(confirm_status='draft')  # Seed a draft for settlement checks.
rejected(lambda: perform(c3, receipt(c3, 'DRAFT-FLOW'), 'receipt', 'draft', [
    {'receivable_line': line3, 'amount': D('1')}]))
print('PASS: register-only replay and draft bill rejection')

# Two separate contracts with one customer share a source invoice capacity.
c4, line4 = fixture('SHARED', customer=c1.customer)
shared = m.RevenueInvoice.objects.get(invoice_code='INV-1')
detail = shared.lines.get()
perform(c4, shared, 'invoice', 'shared-other-contract', [
    {'receivable_line': line4, 'invoice_line': detail, 'amount': D('60')}], mode='existing')
rejected(lambda: perform(c1, shared, 'invoice', 'shared-exhausted', [
    {'receivable_line': line1, 'invoice_line': detail, 'amount': D('1')}], mode='existing'))
print('PASS: available invoice balance accounts for other contracts')


class User:
    pk = 7
    is_authenticated = True
    denied = set()
    hidden = {}

    def has_perm(self, name):
        return name not in self.denied

    def has_perms(self, names):
        return all(self.has_perm(name) for name in names)

    def get_username(self):
        return 'tester'


def restricted(query, user, action):
    assert action == 'view'
    return query.exclude(pk__in=user.hidden.get(query.model.__name__, []))


factory = RequestFactory()
user = User()
view = RevenueContractSettlementView.as_view()
urlpatterns = []


def request_page(contract=c1, kind='receipt', query='', data=None):
    url = f'/settle/{contract.pk}/{kind}/?{query}'
    request = factory.post(url, data) if data is not None else factory.get(url)
    request.user = user
    request.session = {}
    request._messages = FallbackStorage(request)
    return view(request, pk=contract.pk, kind=kind)


templates = [{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'OPTIONS': {'loaders': [
    ('django.template.loaders.locmem.Loader', {'base/layout.html': '{% block content %}{% endblock %}{% block javascript %}{% endblock %}'}),
    ('django.template.loaders.filesystem.Loader', [str(bootstrap.parent.parent / 'netbox_contract/templates')]),
]}}]

import re
from html import unescape

with override_settings(TEMPLATES=templates, ALLOWED_HOSTS=['testserver'], ROOT_URLCONF=__name__), patch.object(QuerySet, 'restrict', restricted, create=True):
    response = request_page(query=f'line={line1.pk}&mode=new')
    assert response.status_code == 200
    html = response.content.decode()
    assert '保存回款并分配' in html and '仅登记' in html and '5.00' in html
    token = unescape(re.search(r'name="operation_token" value="([^"]+)"', html)[1])
    fields = {'operation_token': token, 'settlement-operator': 'tester', 'settlement-approval_batch_no': 'UI',
        'document-bank_flow_no': 'UI-FLOW', 'document-receipt_date': '2020-01-01',
        'document-payer_name': '客户', 'document-amount': '10', 'document-source_system': 'REVENUE_SYS',
        'rows-TOTAL_FORMS': '1', 'rows-INITIAL_FORMS': '1',
        'rows-0-receivable_line': line1.pk, 'rows-0-amount': '5'}
    response = request_page(query=f'line={line1.pk}&mode=new', data=fields)
    assert response.status_code == 302, response.content.decode()
    assert m.RevenueReceipt.objects.filter(bank_flow_no='UI-FLOW').count() == 1
    response = request_page(query=f'line={line1.pk}&mode=new', data=fields)
    assert response.status_code == 302
    assert m.RevenueReceipt.objects.filter(bank_flow_no='UI-FLOW').count() == 1
    assert remaining(line1, 'receipt') == 0
    user.denied = {'netbox_contract.add_revenuereceiptallocation'}
    try:
        request_page()
    except PermissionDenied:
        pass
    else:
        raise AssertionError('Permission not enforced')
    user.denied = set()
    user.hidden = {'RevenueReceivableLine': [line2.pk]}
    response = request_page(contract=c2, query=f'line={line2.pk}')
    assert '当前范围内没有可操作的应收' in response.content.decode()
    user.hidden = {}
    # The same GET filters remain enforced when a forged POST supplies another target.
    forms = SettlementRows({'rows-TOTAL_FORMS': 1, 'rows-INITIAL_FORMS': 0,
        'rows-0-receivable_line': line2.pk, 'rows-0-amount': '1'}, prefix='rows',
        form_kwargs=dict(targets=m.RevenueReceivableLine.objects.filter(pk=line1.pk), user=user,
                         kind='receipt', mode='existing', source=rec))
    assert not forms.is_valid() and 'receivable_line' in forms.errors[0]
    response = request_page(kind='invoice', query='mode=new')
    assert '发票明细' in response.content.decode() and '保存发票并关联应收' in response.content.decode()
    _, extra_line = fixture('ONE-EXTRA', contract=c1)
    token = unescape(re.search(r'name="operation_token" value="([^"]+)"', response.content.decode())[1])
    invoice_fields = {'operation_token': token, 'settlement-operator': 'tester',
        'settlement-approval_batch_no': 'UI-INVOICE', 'document-invoice_code': 'UI-INV',
        'document-invoice_type': 'electronic', 'document-invoice_date': '2020-01-01',
        'document-amount': '80', 'document-source_system': 'REVENUE_SYS',
        'details-TOTAL_FORMS': 3, 'details-INITIAL_FORMS': 1,
        'details-0-item_name': '安装', 'details-0-amount': '30', 'details-1-DELETE': 'on',
        'details-2-item_name': '运维', 'details-2-amount': '50',
        'rows-TOTAL_FORMS': 2, 'rows-INITIAL_FORMS': 1,
        'rows-0-receivable_line': line1.pk, 'rows-0-new_line_no': 1, 'rows-0-amount': '20',
        'rows-1-receivable_line': extra_line.pk, 'rows-1-new_line_no': 3, 'rows-1-amount': '30'}
    response = request_page(kind='invoice', query='mode=new', data=invoice_fields)
    assert response.status_code == 302, response.content.decode()
    saved = m.RevenueInvoice.objects.get(invoice_code='UI-INV')
    assert saved.lines.count() == 2
    assert list(saved.lines.values_list('line_no', flat=True)) == [1, 2]
    assert m.RevenueInvoiceMapping.objects.get(receivable_line=extra_line).invoice_line.line_no == 2
    response = request_page(kind='invoice', query=f'source={saved.pk}&line={extra_line.pk}')
    assert response.status_code == 200 and '可用 30.00' in response.content.decode()
    compact_html = response.content.decode()
    assert 'settlement-layout' in compact_html and 'data-fixed-target=' in compact_html
    assert '载入可用明细与余额' not in compact_html
    assert '本次应收范围' not in compact_html and '使用此明细' in compact_html
    response = request_page(kind='invoice', query=f'source={saved.pk}&line={extra_line.pk}&format=source')
    import json
    source_payload = json.loads(response.content)
    assert source_payload['available'] == '30.00' and len(source_payload['details']) == 2
    assert source_payload['details'][0]['name'] == '安装'
    user.hidden = {'RevenueInvoice': [saved.pk]}
    response = request_page(kind='invoice', query=f'source={saved.pk}&format=source')
    assert response.status_code == 400
    user.hidden = {}

    response = request_page(query='mode=new')
    token = unescape(re.search(r'name="operation_token" value="([^"]+)"', response.content.decode())[1])
    only_fields = {**fields, 'operation_token': token, 'settlement-register_only': 'on',
                   'document-bank_flow_no': 'UI-REGISTER-ONLY'}
    with patch('netbox_contract.settlement_views.reverse', return_value='/settle/'):
        response = request_page(query='mode=new', data=only_fields)
    assert response.status_code == 302 and 'source=' in response.url
    assert m.RevenueReceipt.objects.get(bank_flow_no='UI-REGISTER-ONLY').allocations.count() == 0

    # Render the actual table cells, checking icons, active links, and disabled actions.
    from django.template import Context, engines
    from html.parser import HTMLParser
    from netbox_contract.services.revenue_events import build_revenue_event_rows

    class Cells(HTMLParser):
        def __init__(self, html):
            super().__init__()
            self.elements, self.text = [], []
            self.feed(html)

        def handle_starttag(self, tag, attrs):
            self.elements.append((tag, dict(attrs)))

        def handle_data(self, data):
            self.text.append(data)

        def action(self, label):
            return next((tag, attrs) for tag, attrs in self.elements
                        if tag in ('a', 'button') and attrs.get('aria-label') == label)

    row = build_revenue_event_rows([line1], list(line1.invoice_mappings.all()),
        list(line1.receipt_allocations.all()), url_for=lambda obj: f'/{type(obj).__name__}/{obj.pk}/')[0]
    assert len(row['receipt_links']) == 2  # FLOW-1 has both direct and invoice-attributed allocations.
    permissions = {name: True for name in (
        'change_revenuereceivablebill', 'add_revenueinvoicemapping', 'add_revenuereceiptallocation',
        'view_revenuereceivableline', 'view_revenuereceivablebill')}
    template = engines['django'].engine.get_template('netbox_contract/inc/revenue_event_settlement_cells.html')

    def cells(current, perms=permissions):
        with patch('django.urls.reverse', return_value='/operation/'):
            return Cells(template.render(Context({'row': current, 'object': c1,
                'request': factory.get('/test/?event_period=2020-01'),
                'perms': {'netbox_contract': perms}})))

    rendered = cells(row)
    assert rendered.action('关联发票')[0] == 'a'
    assert 'disabled' in rendered.action('关联回款不可用')[1]
    assert rendered.action('修改账单')[0] == 'a'
    assert rendered.action('查看链路')[0] == 'button'
    labels = [attrs.get('aria-label') for tag, attrs in rendered.elements if tag == 'i']
    assert '部分额度关联发票' in labels and '足额回款' in labels
    assert len([attrs for tag, attrs in rendered.elements
                if tag == 'a' and attrs.get('href', '').startswith('/RevenueReceipt/')]) == 2
    for text in ('账单确认后', '已足额关联发票', '已收齐', '查看链路', '关联发票', '关联回款'):
        assert text not in ''.join(rendered.text)
    draft = {**row, 'bill': SimpleNamespace(pk=line1.bill.pk, confirm_status='draft')}
    assert 'disabled' in cells(draft).action('关联发票不可用')[1]
    assert cells(draft).action('修改账单')[0] == 'a'
    canceled = {**row, 'bill': SimpleNamespace(pk=line1.bill.pk, confirm_status='canceled')}
    assert 'disabled' in cells(canceled).action('修改账单不可用')[1]
    assert 'disabled' in cells(row, {}).action('关联发票不可用')[1]
    full_invoice = {**row, 'mapped_amount': row['net_amount'], 'uninvoiced_amount': D('0'),
                    'receipted_amount': D('50'), 'unreceived_amount': D('50')}
    rendered = cells(full_invoice)
    assert 'disabled' in rendered.action('关联发票不可用')[1]
    assert rendered.action('关联回款')[0] == 'a'
    labels = [attrs.get('aria-label') for tag, attrs in rendered.elements if tag == 'i']
    assert '足额关联发票' in labels and '部分回款' in labels
    print('PASS: separate document links, deduplication, status icons and draft/full/canceled/permission action states')
    if '--preview' in __import__('sys').argv:
        preview_dir = bootstrap.parent.parent / 'artifacts/settlement-preview'
        preview_dir.mkdir(parents=True, exist_ok=True)
        css = (bootstrap.parent.parent / 'netbox_contract/static/netbox_contract/revenue_settlement.css').read_text()
        base_css = '''
        *{box-sizing:border-box}body{margin:0;padding:28px;background:#f6f8fb;color:#243347;font:14px Arial,"Microsoft YaHei",sans-serif}
        a{color:#008b88;text-decoration:none}h1,h2,h3,p{margin-top:0}.h3{font-size:22px}.small{font-size:12px}.text-muted{color:#758292}
        .card{background:#fff;border:1px solid #dce1e7;border-radius:8px;overflow:hidden}.btn{display:inline-block;border:1px solid #cbd3db;border-radius:5px;padding:8px 12px;font-size:13px;background:white;color:#4e6073;cursor:pointer;white-space:nowrap}.btn-primary{background:#008b88;color:white;border-color:#008b88}.btn-sm{padding:5px 9px;font-size:12px}.btn-outline-primary{color:#008b88;border-color:#008b88}.btn-group{display:flex;gap:4px}
        .form-label{display:block}.form-control,.form-select{display:block;width:100%;border:1px solid #dce1e7;background:white;border-radius:5px;padding:7px 10px;color:#34445a}.form-check-input{width:16px;height:16px}.badge{padding:4px 6px;font-size:11px;border-radius:4px}.bg-success-lt{background:#e7f5ee;color:#258356}
        .d-flex{display:flex}.align-items-center{align-items:center}.justify-content-between{justify-content:space-between}.ms-auto{margin-left:auto}.gap-2{gap:8px}.gap-3{gap:16px}.mb-1{margin-bottom:4px}.mb-2{margin-bottom:8px}.mb-3{margin-bottom:16px}.mt-2{margin-top:8px}.mx-2{margin:0 8px}.mb-0{margin-bottom:0}.table{width:100%;border-collapse:collapse}.table th{text-align:left;font-weight:500;background:#f6f8fb;color:#758292}.table td,.table th{padding:9px;border-bottom:1px solid #e9edf1}.text-end{text-align:right!important}.table-responsive{overflow:auto}[hidden]{display:none!important}.visually-hidden{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0)}.py-3{padding:16px}.opacity-50{opacity:.5}
        '''
        for kind, mode in [('invoice', 'existing'), ('invoice', 'new'), ('receipt', 'existing')]:
            source_id = saved.pk if kind == 'invoice' else rec.pk
            response = request_page(kind=kind, query=f'mode={mode}&source={source_id}&line={extra_line.pk}')
            html = response.content.decode()
            html = re.sub(r'<link[^>]+revenue_settlement.css[^>]*>', '', html)
            html = re.sub(r'<script[^>]+revenue_settlement.js[^>]*></script>', '', html)
            output = (f'<!doctype html><html><head><meta charset="utf-8"><style>{base_css}{css}</style>'
                      f'</head><body>{html}</body></html>')
            (preview_dir / f'{kind}-{mode}.html').write_text(output, encoding='utf-8')
print('PASS: real templates render, contextual POST persists and replays, permissions and forged target are enforced')

# Apply/reverse the real migration and compare model state, preserving all business facts.
import importlib.util
from django.db import connection
from django.db.migrations.state import ProjectState, ModelState
from django.apps import apps

spec = importlib.util.spec_from_file_location('settlement_migration',
    bootstrap.parent.parent / 'netbox_contract/migrations/0070_revenuesettlementoperation.py')
migration_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration_module)
migration = migration_module.Migration('0070', 'netbox_contract')
state = ProjectState()
for model in apps.get_models():
    if model is not m.RevenueSettlementOperation:
        state.add_model(ModelState.from_model(model))
facts = (m.RevenueInvoiceMapping.objects.count(), m.RevenueReceiptAllocation.objects.count())
with connection.schema_editor() as editor:
    migration.unapply(state.clone(), editor)
with connection.schema_editor() as editor:
    final = migration.apply(state.clone(), editor)
actual = final.apps.get_model('netbox_contract', 'RevenueSettlementOperation')
for name in ('id', 'key', 'contract', 'result', 'created_at'):
    assert actual._meta.get_field(name).deconstruct()[3] == m.RevenueSettlementOperation._meta.get_field(name).deconstruct()[3]
assert facts == (m.RevenueInvoiceMapping.objects.count(), m.RevenueReceiptAllocation.objects.count())
print('PASS: 0070 migration reverses/applies, matches model state and preserves invoice/receipt facts')
