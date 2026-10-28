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
line3.bill.save()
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

    response = request_page(query='mode=new')
    token = unescape(re.search(r'name="operation_token" value="([^"]+)"', response.content.decode())[1])
    only_fields = {**fields, 'operation_token': token, 'settlement-register_only': 'on',
                   'document-bank_flow_no': 'UI-REGISTER-ONLY'}
    with patch('netbox_contract.settlement_views.reverse', return_value='/settle/'):
        response = request_page(query='mode=new', data=only_fields)
    assert response.status_code == 302 and 'source=' in response.url
    assert m.RevenueReceipt.objects.get(bank_flow_no='UI-REGISTER-ONLY').allocations.count() == 0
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
