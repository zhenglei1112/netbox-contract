"""Run production calendar controller/persistence against an isolated SQLite schema.

This supplements (and does not replace) the full NetBox/PostgreSQL test suite.
Pass --serve to inspect the real templates and JavaScript with synthetic data.
"""

import ast
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from urllib.parse import urlencode

import django
from django.conf import settings


ROOT = Path(__file__).resolve().parents[1]
urlpatterns = []
settings.configure(
    INSTALLED_APPS=[], SECRET_KEY='isolated-generation-test-only', USE_TZ=True, TIME_ZONE='Asia/Shanghai',
    DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
    STATIC_URL='/static/', ALLOWED_HOSTS=['localhost', '127.0.0.1'], ROOT_URLCONF=__name__,
    TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates',
                'DIRS': [str(ROOT / 'netbox_contract/templates')],
                'OPTIONS': {'loaders': [
                    ('django.template.loaders.locmem.Loader', {
                        'base/layout.html': '<!doctype html><html lang="zh-CN" data-bs-theme="light">'
                        '<head><meta name="viewport" content="width=device-width, initial-scale=1">'
                        '<link rel="stylesheet" href="/static/netbox.css"><title>{% block title %}{% endblock %}'
                        '</title></head><body class="p-3">{% block content %}{% endblock %}</body></html>',
                    }), 'django.template.loaders.filesystem.Loader',
                ], 'libraries': {'humanize': 'django.contrib.humanize.templatetags.humanize',
                                 'revenue_status': 'netbox_contract.templatetags.revenue_status'},
                            'context_processors': ['django.template.context_processors.request']}}],
)
django.setup()

from django import forms  # noqa: E402
from django.contrib import messages  # noqa: E402
from django.contrib.messages.storage.fallback import FallbackStorage  # noqa: E402
from django.core import signing  # noqa: E402
from django.core.exceptions import PermissionDenied  # noqa: E402
from django.core.serializers.json import DjangoJSONEncoder  # noqa: E402
from django.db import connection, models, transaction  # noqa: E402
from django.http import JsonResponse  # noqa: E402
from django.shortcuts import get_object_or_404, redirect, render  # noqa: E402
from django.template.loader import render_to_string  # noqa: E402
from django.test import RequestFactory  # noqa: E402
from django.utils import timezone  # noqa: E402
from django.views import View  # noqa: E402

package = ModuleType('netbox_contract')
package.__path__ = [str(ROOT / 'netbox_contract')]
sys.modules['netbox_contract'] = package
choice_module = ModuleType('netbox_contract.models')
choice_module.__dict__.update(ChoiceSet=object, _=lambda value: value)
for choice_node in ast.parse((ROOT / 'netbox_contract/models.py').read_text(encoding='utf-8')).body:
    if isinstance(choice_node, ast.ClassDef) and choice_node.name.startswith('Revenue') and choice_node.name.endswith('Choices'):
        exec(compile(ast.Module(body=[choice_node], type_ignores=[]), '<production-choice>', 'exec'), choice_module.__dict__)
sys.modules['netbox_contract.models'] = choice_module
package.models = choice_module
from netbox_contract.services.revenue_generation_calendar import (  # noqa: E402
    build_generation_calendar, generation_fingerprint, select_generation_range,
)


class RestrictedQuerySet(models.QuerySet):
    def restrict(self, user, action):
        return self


def model(model_name, **fields):
    return type(model_name, (models.Model,), {
        '__module__': __name__, 'Meta': type('Meta', (), {'app_label': 'generation_check'}),
        'objects': RestrictedQuerySet.as_manager(), **fields,
    })


def text(default=''):
    return models.CharField(max_length=255, default=default, blank=True)


def money(default=0, null=False):
    return models.DecimalField(max_digits=14, decimal_places=2, default=default, null=null)


def fk(target, **kwargs):
    return models.ForeignKey(target, on_delete=models.CASCADE, **kwargs)


Customer = model('Customer', name=text())
Project = model('Project', name=text())
Contract = model('RevenueContract', customer=fk(Customer), contract_code=text(),
                 projects=property(lambda self: Project.objects.all()),
                 get_absolute_url=lambda self: '/contract/')
ContractLine = model('RevenueContractLine', contract=fk(Contract, related_name='lines'), project=fk(Project),
                     charge_item=text(), status=text('active'), unit_price=money(100), quantity=money(1),
                     valid_from=models.DateField(), valid_to=models.DateField(null=True),
                     __str__=lambda self: self.charge_item)
Rule = model('RevenueBillingRule', contract_line=fk(ContractLine), rule_type=text('recurring'),
             billing_cycle=text('month'), billing_cycle_mode=text('calendar'),
             billing_direction=text('postpay'), 
             receivable_date=models.DateField(null=True), amount_method=text('fixed'),
             proration_rule=text('none'), rounding_precision=text('2'), 
             status=text('effective'), is_active=models.BooleanField(default=True),
              payment_term_days=models.IntegerField(default=30),
             bill_generation_day=models.IntegerField(default=15, null=True),
             billing_month_offset=models.IntegerField(null=True), is_month_end=models.BooleanField(default=False),
             valid_from=models.DateField(null=True), valid_to=models.DateField(null=True),
             **{name: money(None, null=True) for name in (
                 'unit_price', 'quantity', 'fixed_amount', 'milestone_percentage', 'total_cap_amount',
             )}, __str__=lambda self: self.rule_type)
Bill = model('RevenueReceivableBill', customer=fk(Customer), contract=fk(Contract), project=fk(Project, null=True),
             bill_code=models.CharField(max_length=255, unique=True), billing_period=text(),
             receivable_date=models.DateField(), due_date=models.DateField(),
             **{name: text() for name in (
                 'confirm_status', 'invoice_status', 'receipt_status', 'ageing_status', 'risk_status',
             )}, **{name: money() for name in ('amount', 'sla_deduction', 'net_amount')},
             get_absolute_url=lambda self: f'/bill/{self.pk}/')
Line = model('RevenueReceivableLine', bill=fk(Bill, related_name='lines'), contract_line=fk(ContractLine),
             billing_rule=fk(Rule), status=text('active'),
             canonical_period=text(), start_date=models.DateField(), end_date=models.DateField(),
             receivable_date=models.DateField(null=True), due_date=models.DateField(null=True),
             idempotent_key=models.CharField(max_length=255, unique=True), risk_status=text(),
             calculation_snapshot=models.JSONField(default=dict),
             **{name: money() for name in ('amount', 'sla_deduction', 'net_amount')})
Segment = model('RevenueBillingSegment', contract_line=fk(ContractLine), billing_rule=fk(Rule),
                receivable_line=fk(Line), segment_start=models.DateField(), segment_end=models.DateField(),
                change_trigger=text(), billing_rule_snapshot=models.JSONField(default=dict),
                **{name: money() for name in ('unit_price', 'quantity', 'amount')})
all_models = (Customer, Project, Contract, ContractLine, Rule, Bill, Line, Segment)
with connection.schema_editor() as editor:
    for item in all_models:
        editor.create_model(item)

forms_tree = ast.parse((ROOT / 'netbox_contract/forms.py').read_text(encoding='utf-8-sig'))
form_node = next(n for n in forms_tree.body if isinstance(n, ast.ClassDef)
                 and n.name == 'RevenueGenerationCalendarForm')
namespace = dict(
    globals(), forms=forms, messages=messages, DjangoJSONEncoder=DjangoJSONEncoder,
    JsonResponse=JsonResponse, get_object_or_404=get_object_or_404, redirect=redirect, render=render,
    render_to_string=render_to_string, View=View, build_generation_calendar=build_generation_calendar,
    generation_fingerprint=generation_fingerprint, urlencode=urlencode,
)
exec(compile(ast.Module(body=[form_node], type_ignores=[]), '<production-calendar-form>', 'exec'), namespace)
calendar_form = namespace['RevenueGenerationCalendarForm']
namespace['forms'] = SimpleNamespace(RevenueGenerationCalendarForm=calendar_form)
namespace['plugin_models'] = SimpleNamespace(**{item.__name__: item for item in all_models})
tree = ast.parse((ROOT / 'netbox_contract/views.py').read_text(encoding='utf-8-sig'))
names = {'_persist_receivable_preview', '_load_generation_calendar', '_generation_scope',
         'RevenueContractGenerateReceivablesView'}
nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names]
exec(compile(ast.Module(body=nodes, type_ignores=[]), '<production-calendar-views>', 'exec'), namespace)
persist = namespace['_persist_receivable_preview']
load = namespace['_load_generation_calendar']
controller = namespace['RevenueContractGenerateReceivablesView']()

customer = Customer.objects.create(name='日历测试客户')
project = Project.objects.create(name='测试项目')
contract = Contract.objects.create(customer=customer, contract_code='CALENDAR-TEST')
line = ContractLine.objects.create(contract=contract, project=project, charge_item='专线月租',
                                   valid_from=date(2025, 1, 1))
rule = Rule.objects.create(contract_line=line)
year = timezone.localdate().year - 1
data = {'range_type': 'quarter', 'year': year, 'month': 4, 'quarter': 2, 'confirm_status': 'draft'}
factory = RequestFactory()


def request(method='get', payload=None, allowed=True):
    req = getattr(factory, method)('/generate/', data=payload or data)
    req.user = SimpleNamespace(has_perm=lambda permission: allowed, has_perms=lambda permissions: allowed)
    req.session = {}
    req._messages = FallbackStorage(req)
    return req


def validate():
    form = calendar_form(data)
    assert form.is_valid(), form.errors.as_data()
    assert form.cleaned_data['start'] == date(year, 4, 1)
    assert form.cleaned_data['end'] == date(year, 6, 30)
    for kind in ('month', 'quarter', 'year'):
        assert calendar_form({**data, 'range_type': kind}).is_valid()
    assert not calendar_form({**data, 'quarter': 5}).is_valid()
    calendar = load(contract, year)
    preview = select_generation_range(calendar, form.cleaned_data['start'], form.cleaned_data['end'])
    assert preview['create_count'] == 3
    fragment = controller.calendar_response(request(payload={**data, 'format': 'calendar'}),
                                            contract, form.cleaned_data, calendar=calendar)
    html = json.loads(fragment.content)['html']
    assert html.count('data-calendar-month=') == 12
    assert html.count('is-selected') == 3
    assert '专线月租' in html
    scope = namespace['_generation_scope'](contract, form.cleaned_data, preview)
    token = signing.dumps(scope, salt='revenue-generation')

    # Roll back real ORM writes if a later segment creation fails.
    from unittest.mock import patch
    original_create = Segment.objects.create
    count = 0

    def fail_second(**kwargs):
        nonlocal count
        count += 1
        if count == 2:
            raise RuntimeError('simulated segment failure')
        return original_create(**kwargs)

    try:
        with transaction.atomic(), patch.object(Segment.objects, 'create', side_effect=fail_second):
            persist(contract, preview, 'draft')
    except RuntimeError:
        pass
    else:
        raise AssertionError('Expected injected failure')
    assert Bill.objects.count() == Line.objects.count() == Segment.objects.count() == 0

    response = controller.post(request('post', {**data, 'confirm': '1', 'preview_token': token}), contract.pk)
    assert response.status_code == 302
    assert Line.objects.count() == Segment.objects.count() == Bill.objects.count() == 3
    assert set(Bill.objects.values_list('billing_period', flat=True)) == {f'{year}-04', f'{year}-05', f'{year}-06'}
    snapshots = Line.objects.values_list('calculation_snapshot', flat=True)
    assert all(isinstance(value['cycle_start'], str) for value in snapshots)
    repeated = controller.post(request('post', {**data, 'confirm': '1', 'preview_token': token}), contract.pk)
    assert repeated.status_code == 200
    assert Line.objects.count() == 3
    assert '重新确认' in repeated.content.decode()
    try:
        controller.post(request('post', {**data, 'confirm': '1', 'preview_token': token}, allowed=False), contract.pk)
    except PermissionDenied:
        pass
    else:
        raise AssertionError('Missing generation permission must be rejected')
    # A changed price invalidates a preview before any write.
    changed = {**data, 'quarter': 3}
    form = calendar_form(changed)
    assert form.is_valid()
    fresh = select_generation_range(load(contract, year), form.cleaned_data['start'], form.cleaned_data['end'])
    stale = signing.dumps(namespace['_generation_scope'](contract, form.cleaned_data, fresh), salt='revenue-generation')
    rule.unit_price = Decimal('200')
    rule.save()
    response = controller.post(request('post', {**changed, 'confirm': '1', 'preview_token': stale}), contract.pk)
    assert response.status_code == 200
    assert Line.objects.count() == 3
    current = select_generation_range(load(contract, year), form.cleaned_data['start'], form.cleaned_data['end'])
    with patch('django.core.signing.time.time', return_value=0):
        expired = signing.dumps(namespace['_generation_scope'](contract, form.cleaned_data, current),
                                salt='revenue-generation')
    controller.post(request('post', {**changed, 'confirm': '1', 'preview_token': expired}), contract.pk)
    assert Line.objects.count() == 3

    # A second source with matching dates appends to the existing draft bill.
    extra_line = ContractLine.objects.create(
        contract=contract, project=project, charge_item='补充月租', valid_from=date(year, 4, 1),
        valid_to=date(year, 4, 30), unit_price=Decimal('77'),
    )
    Rule.objects.create(contract_line=extra_line, billing_direction='prepay', billing_month_offset=0)
    old_bill = Bill.objects.get(billing_period=f'{year}-04')
    bill_count = Bill.objects.count()
    extra = select_generation_range(load(contract, year), date(year, 4, 1), date(year, 4, 30))
    with transaction.atomic():
        appended = persist(contract, extra, 'draft')
    assert appended['created_lines'] == 1
    assert Bill.objects.count() == bill_count
    old_bill.refresh_from_db()
    assert old_bill.net_amount == Decimal('177')
    # Stage batches use segment_start/segment_end rather than recurring aliases.
    stage_line = ContractLine.objects.create(
        contract=contract, project=project, charge_item='阶段验收款', unit_price=Decimal('500'), valid_from=date(year, 1, 1),
    )
    stage_rule = Rule.objects.create(
        contract_line=stage_line, rule_type='milestone', 
        receivable_date=date(year, 3, 2), bill_generation_day=None, billing_cycle='', fixed_amount=Decimal('500'),
    )
    stage_preview = select_generation_range(load(contract, year), date(year, 3, 1), date(year, 3, 31))
    with transaction.atomic():
        stage_result = persist(contract, stage_preview, 'confirmed')
    assert stage_result['created_lines'] == 2  # March recurring charge plus the milestone.
    stage_saved = Line.objects.get(billing_rule=stage_rule)
    assert stage_saved.receivable_date == date(year, 3, 2)
    assert Segment.objects.get(receivable_line=stage_saved).segment_start == date(year, 3, 2)
    assert stage_saved.bill.confirm_status == 'confirmed'
    # Rolling periods survive preview -> persistence without losing their anchor.
    rolling_line = ContractLine.objects.create(
        contract=contract, project=project, charge_item='对日月租',
        valid_from=date(year - 1, 12, 15), valid_to=date(year, 1, 20),
        unit_price=Decimal('310'),
    )
    rolling_rule = Rule.objects.create(contract_line=rolling_line, billing_cycle_mode='anniversary',
                                       proration_rule='actual_days')
    rolling_preview = select_generation_range(load(contract, year), date(year, 3, 1), date(year, 3, 31))
    rolling_row = next(row for row in rolling_preview['rows']
                       if row['contract_line'].pk == rolling_line.pk)
    assert rolling_row['period_start'] == date(year, 1, 15)
    assert rolling_row['period_end'] == date(year, 2, 14)
    assert rolling_row['amount'] == Decimal('60')
    with transaction.atomic():
        persist(contract, rolling_preview, 'draft')
    saved = Line.objects.get(billing_rule=rolling_rule, canonical_period=f'{year}-01')
    assert saved.start_date == date(year, 1, 15) and saved.end_date == date(year, 1, 20)
    assert saved.amount == rolling_row['amount']
    assert saved.receivable_date == date(year, 3, 15)
    assert saved.bill.billing_period == f'{year}-03'
    assert saved.calculation_snapshot['cycle_anchor'] == f'{year - 1}-12-15'
    snapshot = Segment.objects.get(receivable_line=saved).billing_rule_snapshot
    assert snapshot['billing_cycle_mode'] == 'anniversary'
    assert snapshot['cycle_anchor'] == f'{year - 1}-12-15'
    repeated = select_generation_range(load(contract, year), date(year, 3, 1), date(year, 3, 31))
    assert repeated['create_count'] == 0
    print('Calendar ORM: ranges, templates, grouping, rollback, replay, stale preview, permissions and rolling persistence passed.')


if __name__ == '__main__':
    validate()
    if '--serve' in sys.argv:
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from urllib.parse import parse_qs, urlsplit

        sample_year = timezone.localdate().year
        initial = select_generation_range(
            load(contract, sample_year), date(sample_year, 1, 1), date(sample_year, 3, 31),
        )
        with transaction.atomic():
            persist(contract, initial, 'draft')
        Bill.objects.filter(billing_period=f'{sample_year}-02').update(confirm_status='confirmed')
        quarter_line = ContractLine.objects.create(
            contract=contract, project=project, charge_item='机柜季度租赁', valid_from=date(sample_year - 1, 1, 1),
        )
        Rule.objects.create(contract_line=quarter_line, billing_cycle='quarter', unit_price=Decimal('1200'))
        stage_line = ContractLine.objects.create(
            contract=contract, project=project, charge_item='项目验收尾款', valid_from=date(sample_year, 1, 1),
        )
        Rule.objects.create(contract_line=stage_line, rule_type='milestone', 
                            fixed_amount=Decimal('5000'), bill_generation_day=None, billing_cycle='')

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.respond('get')

            def do_POST(self):
                self.respond('post')

            def respond(self, method):
                path = urlsplit(self.path).path
                if path.startswith('/static/'):
                    relative = path.removeprefix('/static/')
                    if relative == 'netbox.css':
                        file = Path('D:/Src/netbox/netbox/project-static/dist/netbox.css')
                    else:
                        root = (ROOT / 'netbox_contract/static').resolve()
                        file = (root / relative).resolve()
                        if not file.is_relative_to(root):
                            self.send_error(404)
                            return
                    if not file.is_file():
                        self.send_error(404)
                        return
                    content = file.read_bytes()
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/css' if file.suffix == '.css' else 'application/javascript')
                    self.end_headers()
                    self.wfile.write(content)
                    return
                if method == 'get':
                    req = factory.get(self.path)
                else:
                    payload = parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
                    req = factory.post(self.path, data={key: values[-1] for key, values in payload.items()})
                req.user = SimpleNamespace(has_perm=lambda p: True, has_perms=lambda p: True)
                req.session = {}
                req._messages = FallbackStorage(req)
                response = getattr(controller, method)(req, contract.pk)
                content = response.content
                if req.GET.get('theme') == 'dark':
                    content = content.replace(b'data-bs-theme="light"', b'data-bs-theme="dark"')
                self.send_response(response.status_code)
                for name, value in response.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(content)

        server = HTTPServer(('127.0.0.1', 0), Handler)
        print(f'Synthetic preview at http://127.0.0.1:{server.server_port}/generate/', flush=True)
        server.serve_forever()
