"""Execute production revenue models/services against an isolated Django database.

NetBox-specific abstract presentation features are substituted; model bodies,
transaction guards, relationships and database constraints are production code.
Use --postgres with PRICING_TEST_DATABASE JSON to run the same checks on PostgreSQL.
"""

import ast
import copy
import datetime
import json
from django.core.serializers.json import DjangoJSONEncoder
from importlib.machinery import ModuleSpec
import os
from pathlib import Path
import sys
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
package = ModuleType('netbox_contract')
package.__path__ = [str(ROOT / 'netbox_contract')]
sys.modules['netbox_contract'] = package
module = ModuleType('netbox_contract.models')
module.__spec__ = ModuleSpec('netbox_contract.models', loader=None)
module.__file__ = str(ROOT / 'netbox_contract/models.py')
sys.modules[module.__name__] = module
package.models = module

from django.apps import AppConfig

app_module = ModuleType('pricing_check_app')


class PricingCheckConfig(AppConfig):
    name = 'netbox_contract'
    path = str(ROOT / 'netbox_contract')


app_module.PricingCheckConfig = PricingCheckConfig
sys.modules[app_module.__name__] = app_module
from django.conf import settings

settings.configure(
    INSTALLED_APPS=['pricing_check_app.PricingCheckConfig'],
    SECRET_KEY='engineering-pricing-tests',
    USE_I18N=False,
    USE_TZ=True,
    DATABASES={
        'default': json.loads(os.environ['PRICING_TEST_DATABASE'])
        if '--postgres' in sys.argv
        else {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}
    },
)
import django

django.setup()
from django.core.exceptions import ValidationError
from django.db import connection, models, transaction, IntegrityError
from django.utils import timezone
from decimal import Decimal, ROUND_HALF_UP
from netbox_contract.services.revenue_pricing import AMOUNT_METHOD_CHOICES, PRICING_CHOICES, line_amount
from netbox_contract.validators import validate_pdf_attachment


class Tag(models.Model):
    name = models.CharField(max_length=100)

    class Meta:
        app_label = 'netbox_contract'


class NetBoxModel(models.Model):
    tags = models.ManyToManyField(Tag, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    last_updated = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        app_label = 'netbox_contract'


class ChoiceMeta(type):
    def __iter__(cls):
        return iter([(entry[0], entry[1]) for entry in cls.CHOICES])


class ChoiceSet(metaclass=ChoiceMeta):
    pass


namespace = module.__dict__
namespace.update(
    {
        'models': models,
        'transaction': transaction,
        'NetBoxModel': NetBoxModel,
        'Tag': Tag,
        'datetime': datetime,
        'timedelta': datetime.timedelta,
        'Decimal': Decimal,
        'timezone': timezone,
        'ValidationError': ValidationError,
        'MinValueValidator': __import__('django.core.validators', fromlist=['MinValueValidator']).MinValueValidator,
        '_': lambda v: v,
        'ChoiceSet': ChoiceSet,
        'PRICING_CHOICES': PRICING_CHOICES,
        'AMOUNT_METHOD_CHOICES': AMOUNT_METHOD_CHOICES,
        'line_amount': line_amount,
        'validate_pdf_attachment': validate_pdf_attachment,
        'reverse': lambda *a, **k: '/test/',
    }
)
tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8-sig'))
classes = [
    n
    for n in tree.body
    if isinstance(n, ast.ClassDef) and (n.name == 'ContractBaseModel' or n.name.startswith('Revenue'))
]
for node in classes:
    for item in ast.walk(node):
        if (
            isinstance(item, ast.keyword)
            and item.arg == 'choices'
            and isinstance(item.value, ast.Name)
            and item.value.id.endswith('Choices')
        ):
            item.value = ast.Call(func=ast.Name(id='list', ctx=ast.Load()), args=[item.value], keywords=[])
    exec(
        compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), module.__file__, 'exec'), namespace
    )
# Apply the production localization used by migration field state.
localize = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_apply_revenue_verbose_names')
exec(compile(ast.Module(body=[localize], type_ignores=[]), module.__file__, 'exec'), namespace)
namespace['_apply_revenue_verbose_names']()

from netbox_contract.status_badges import (
    MODEL_STATUS_CHOICES, FIELD_STATUS_CHOICES, status_badge, forecast_badge, color_badge,
    make_status_renderer,
)
for model_name, model_class in list(namespace.items()):
    if not isinstance(model_class, type) or not issubclass(model_class, models.Model):
        continue
    if not model_name.startswith('Revenue'):
        continue
    for model_field in model_class._meta.fields:
        choice_name = (MODEL_STATUS_CHOICES.get(model_name) if model_field.name == 'status'
                       else FIELD_STATUS_CHOICES.get(model_field.name))
        if not choice_name:
            continue
        for code, label, tone in namespace[choice_name].CHOICES:
            record = model_class(**{model_field.name: code})
            html = str(status_badge(record, model_field.name))
            expected = 'secondary' if tone == 'grey' else tone
            assert f'bg-{expected}-lt' in html and str(label) in html, (model_name, model_field.name, code, html)
            assert make_status_renderer(model_field.name, plain=True)(record) == label
assert '&lt;script&gt;' in str(color_badge('<script>', 'red'))
print('PASS: all production revenue status choices render their configured colors and escaped labels')

if '--date-migration' in sys.argv:
    import importlib.util
    from django.db.migrations.state import ModelState, ProjectState
    state = ProjectState()
    for model in list(module.__dict__.values()):
        if isinstance(model, type) and issubclass(model, models.Model) and not model._meta.abstract:
            state.add_model(ModelState.from_model(model))
    del state.models[('netbox_contract', 'revenuebillingrule')].fields['receivable_date']
    with connection.schema_editor() as editor:
        for model in state.apps.get_models():
            editor.create_model(model)
    spec = importlib.util.spec_from_file_location('date_migration',
        ROOT / 'netbox_contract/migrations/0063_revenue_billing_rule_receivable_date.py')
    date_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(date_module)
    migration = date_module.Migration('0063', 'netbox_contract')
    assert all(isinstance(op, django.db.migrations.AddField) for op in migration.operations)
    with connection.schema_editor() as editor:
        final = migration.apply(state, editor)
    Rule = final.apps.get_model('netbox_contract', 'RevenueBillingRule')
    field = Rule._meta.get_field('receivable_date')
    expected = namespace['RevenueBillingRule']._meta.get_field('receivable_date')
    assert field.deconstruct()[3] == expected.deconstruct()[3]
    assert field.null and field.blank
    with connection.schema_editor() as editor:
        migration.unapply(final, editor)
    print('PASS: date-only schema migration applies and reverses without data conversion')
    sys.exit(0)

if '--migration' in sys.argv:
    import runpy
    runpy.run_path(str(ROOT / 'testing/check_trigger_removal_migration.py'))
    sys.exit(0)

with connection.schema_editor() as editor:
    for model in module.__dict__.values():
        if isinstance(model, type) and issubclass(model, models.Model) and not model._meta.abstract:
            editor.create_model(model)
from django.db.models.signals import pre_delete
from netbox_contract.services.revenue_pricing_state import protect_deletion

pre_delete.connect(protect_deletion, dispatch_uid='pricing-test-delete')
from netbox_contract.services.revenue_generation import calculate_receivable_batches, build_receivable_generation_preview

assert 'RevenueTriggerRecord' not in namespace
assert 'trigger_record' not in {f.name for f in namespace['RevenueReceivableLine']._meta.fields}
assert not {'trigger_event', 'trigger_offset_days', 'custom_trigger_name', 'stage_amount_mode'}.intersection(
    f.name for f in namespace['RevenueBillingRule']._meta.fields
)
D = Decimal
Customer, Project, Contract, Version, Line, Rule, Bill, Receivable = [
    namespace[n]
    for n in (
        'RevenueCustomer',
        'RevenueProject',
        'RevenueContract',
        'RevenueContractVersion',
        'RevenueContractLine',
        'RevenueBillingRule',
        'RevenueReceivableBill',
        'RevenueReceivableLine',
    )
]
customer = Customer.objects.create(name='Test', usci='TEST')
project = Project.objects.create(name='工程', customer=customer)
contract = Contract.objects.create(
    contract_code='TEST',
    name='Test',
    customer=customer,
    contract_type='milestone',
    sign_date=datetime.date(2026, 1, 1),
    start_date=datetime.date(2026, 1, 1),
)
version = contract.versions.get()
assert version.version_code == '初始版本'
assert version.change_type == 'original' and version.status == 'effective'
assert version.start_date == contract.start_date and version.end_date is None
contract.name = 'Updated contract'
contract.save(update_fields=['name'])
assert contract.versions.count() == 1
version.version_code = 'V1'
version.save(update_fields=['version_code'])
contract.end_date = datetime.date(2026, 12, 31)
contract.save(update_fields=['end_date'])
version.refresh_from_db()
assert version.version_code == 'V1' and version.end_date is None
assert contract.versions.count() == 1

dated_contract = Contract.objects.create(
    contract_code='DATED-INITIAL', customer=customer, sign_date=datetime.date(2026, 1, 1),
    start_date=datetime.date(2026, 2, 1), end_date=datetime.date(2027, 1, 31), status='draft',
)
dated_version = dated_contract.versions.get()
assert dated_version.version_code == '初始版本'
assert dated_version.start_date == dated_contract.start_date and dated_version.end_date == dated_contract.end_date
assert dated_version.change_type == 'original' and dated_version.status == 'effective'

from unittest.mock import patch
with patch.object(Version, 'save', side_effect=RuntimeError('initial version failed')):
    try:
        Contract.objects.create(contract_code='ROLLBACK-INITIAL', customer=customer,
                                sign_date=datetime.date(2026, 1, 1), start_date=datetime.date(2026, 1, 1))
    except RuntimeError:
        pass
    else:
        raise AssertionError('Expected version creation failure')
assert not Contract.objects.filter(contract_code='ROLLBACK-INITIAL').exists()
print('PASS: new contracts get one effective original version, copy dates, do not duplicate on edit and roll back together')
line = Line.objects.create(
    contract=contract,
    contract_version=version,
    project=project,
    charge_item='工程包干',
    pricing_mode='fixed',
    agreed_amount=D('1000000'),
    valid_from=datetime.date(2026, 1, 1),
    valid_to=datetime.date(2026, 6, 30),
    status='active',
)


def rejected(action):
    try:
        with transaction.atomic():
            action()
    except (ValidationError, IntegrityError):
        return
    raise AssertionError('Expected validation rejection')


def make_rule(method='fixed', **extra):
    values = dict(contract_line=line, contract_version=version, rule_type='milestone',
                  amount_method=method, receivable_date=datetime.date(2026, 2, 10),
                  status='effective', is_active=True, proration_rule='none', rounding_precision='2')
    values.update(extra)
    return Rule.objects.create(**values)


prepay = make_rule('percentage', milestone_percentage=D('20'), receivable_date=datetime.date(2026, 1, 10),
                   payment_term_days=0)
progress = make_rule(fixed_amount=D('500000'))
final = make_rule('percentage', milestone_percentage=D('30'), receivable_date=datetime.date(2026, 3, 10))
rejected(lambda: make_rule(fixed_amount=D('1'), receivable_date=None))
rejected(lambda: make_rule('cumulative_percentage'))

view_tree = ast.parse((ROOT / 'netbox_contract/views.py').read_text(encoding='utf-8-sig'))
view_namespace = dict(plugin_models=module, Decimal=D, json=json, DjangoJSONEncoder=DjangoJSONEncoder,
                      timezone=timezone, transaction=transaction,
                      build_receivable_generation_preview=build_receivable_generation_preview)
helpers = {'preview_receivables_for_contract', '_format_chinese_date_range',
           'generate_receivables_for_contract', '_persist_receivable_preview'}
exec(compile(ast.Module(body=[n for n in view_tree.body if isinstance(n, ast.FunctionDef) and n.name in helpers],
                        type_ignores=[]), '<production-generation>', 'exec'), view_namespace)
generate = view_namespace['generate_receivables_for_contract']
for period in ('2026-01', '2026-02', '2026-03'):
    result = generate(contract, period, 'confirmed')
    assert result['created_lines'] == 1, result
    assert generate(contract, period)['created_lines'] == 0
rows = list(Receivable.objects.order_by('receivable_date'))
assert [r.amount for r in rows] == [D('200000'), D('500000'), D('300000')]
assert rows[0].due_date == rows[0].receivable_date
assert rows[0].calculation_snapshot['receivable_date'] == '2026-01-10'
assert namespace['RevenueBillingSegment'].objects.count() == 3
for field, new_value in [('receivable_date', datetime.date(2026, 2, 11)), ('fixed_amount', D('600000'))]:
    setattr(progress, field, new_value)
    rejected(progress.save)
    progress.refresh_from_db()
line.agreed_amount = D('2000000')
rejected(line.save)
line.refresh_from_db()
print('PASS: production generation, stable keys, grouping, snapshots, zero terms and date/amount freezes')

# No cumulative ordering remains: the first bill can be canceled and regenerated independently.
first = rows[0]
first.bill.confirm_status = 'canceled'
rejected(first.bill.save)
first.bill._review_authorized = True
first.bill.save()
first.refresh_from_db()
assert first.status == 'canceled'
from netbox_contract.services.revenue_review import generate_due
views_module = ModuleType('netbox_contract.views')
views_module._persist_receivable_preview = view_namespace['_persist_receivable_preview']
sys.modules[views_module.__name__] = views_module
namespace['RevenueContract'].objects.filter(pk=contract.pk).update(status='effective')
assert generate_due(contract.pk, timezone.localdate()) == (0, 0)
assert generate_due(contract.pk, timezone.localdate(), reopen=first.bill_id) == (1, 1)
assert generate(contract, '2026-01')['created_lines'] == 0
reopened = Receivable.objects.get(billing_rule=prepay, status='active')
assert reopened.idempotent_key == first.idempotent_key
reopened.sla_deduction = D('10000')
reopened.save(update_fields=['sla_deduction'])
reopened.refresh_from_db()
reopened.bill.refresh_from_db()
assert reopened.net_amount == D('190000')
assert reopened.bill.sla_deduction == D('10000') and reopened.bill.net_amount == D('190000')
assert generate(contract, '2026-01')['created_lines'] == 0
for value in (D('-1'), D('200001'), D('0.001')):
    reopened.sla_deduction = value
    rejected(reopened.save)
    reopened.refresh_from_db()
    assert reopened.sla_deduction == D('10000')
reopened.sla_deduction = D('0')
reopened.save()
reopened.refresh_from_db()
assert reopened.net_amount == D('200000')
invoice = namespace['RevenueInvoice'].objects.create(
    customer=customer, invoice_code='SLA-INVOICE', invoice_date=datetime.date(2026, 1, 15), amount=D('180000'))
invoice_line = namespace['RevenueInvoiceLine'].objects.create(invoice=invoice, line_no=1, amount=D('180000'))
rejected(lambda: namespace['RevenueInvoiceMapping'].objects.create(
    receivable_line=reopened, invoice_line=invoice_line, mapped_amount=D('180000'), status='active'))
assert reopened.bill.confirm_status == 'draft'
reopened.bill._review_authorized = True
reopened.bill.confirm_status = 'confirmed'
reopened.bill.save(update_fields=['confirm_status'])
mapping = namespace['RevenueInvoiceMapping'].objects.create(
    receivable_line=reopened, invoice_line=invoice_line, mapped_amount=D('180000'), status='active')
reopened.sla_deduction = D('20000')
rejected(reopened.save)
reopened.sla_deduction = D('20000.01')
rejected(reopened.save)
reopened.refresh_from_db()
assert reopened.net_amount == D('200000')
mapping.status = 'unmapped'
mapping.save()
receipt = namespace['RevenueReceipt'].objects.create(
    customer=customer, receipt_date=datetime.date(2026, 1, 20), amount=D('180000'), bank_flow_no='SLA-RECEIPT')
allocation = namespace['RevenueReceiptAllocation'].objects.create(
    receipt=receipt, receivable_line=reopened, allocated_amount=D('180000'), allocation_type='direct_receipt',
    status='active', operator='test', approval_batch_no='SLA-TEST')
reopened.sla_deduction = D('20000.01')
rejected(reopened.save)
allocation.status = 'canceled'
allocation.save()
reopened.sla_deduction = reopened.amount
rejected(reopened.save)
reopened.refresh_from_db()
assert generate(contract, '2026-01')['created_lines'] == 0
print('PASS: SLA deduction, full deduction, invoice/receipt bounds, bill totals and stable billing capacity')

# Run the complete production rule form, including its real field whitelist and defaults.
from django import forms
from netbox_contract.services import revenue_pricing_forms as form_policy
from netbox_contract.billing_rule_fields import BILLING_RULE_FIELDS, BILLING_RULE_TYPES
form_policy.reverse = lambda *a, **k: '/api/test/0/'

class DynamicChoice(forms.ModelChoiceField):
    def __init__(self, *args, query_params=None, **kwargs):
        super().__init__(*args, **kwargs)

forms_tree = ast.parse((ROOT / 'netbox_contract/forms.py').read_text(encoding='utf-8-sig'))
form_globals = dict(namespace, forms=forms, NetBoxModelForm=forms.ModelForm, DatePicker=forms.DateInput,
                    DynamicModelChoiceField=DynamicChoice, BILLING_RULE_FIELDS=BILLING_RULE_FIELDS,
                    BILLING_RULE_TYPES=BILLING_RULE_TYPES)
form_globals.update(__name__='netbox_contract.forms', __package__='netbox_contract')
field_spec = next(n for n in forms_tree.body if isinstance(n, ast.Assign)
                  and any(getattr(t, 'id', '') == '_REVENUE_FORM_FIELDS' for t in n.targets))
exec(compile(ast.Module(body=[field_spec], type_ignores=[]), '<production-fields>', 'exec'), form_globals)
for name in ('RevenueModelForm', 'RevenueBillingRuleForm'):
    cls = next(n for n in forms_tree.body if isinstance(n, ast.ClassDef) and n.name == name)
    exec(compile(ast.Module(body=[cls], type_ignores=[]), '<production-form>', 'exec'), form_globals)
RuleForm = form_globals['RevenueBillingRuleForm']
unit_line = Line.objects.create(contract=contract, contract_version=version, project=project,
    charge_item='monthly', product_category='maintenance', pricing_mode='unit', unit_price=D('100'),
    quantity=D('2'), unit='unit', valid_from=datetime.date(2026, 1, 1), status='active')
data = dict(contract_line=unit_line.pk, rule_type='recurring', billing_cycle='month',
            billing_cycle_mode='calendar', billing_direction='postpay', bill_generation_day='15',
            payment_term_days='30', proration_rule='none', rounding_precision='2', status='effective', is_active=True)
recurring_form = RuleForm(data=data)
assert recurring_form.is_valid(), recurring_form.errors
recurring_form.save()
data.update(rule_type='one_time', contract_line=line.pk, amount_method='fixed', fixed_amount='100',
            receivable_date='2026-04-01', billing_cycle='invalid-stale-cycle')
stage_form = RuleForm(data=data)
assert stage_form.is_valid(), stage_form.errors
assert stage_form.cleaned_data['billing_cycle'] == ''
assert 'trigger_event' not in stage_form.fields and 'stage_amount_mode' not in stage_form.fields
assert 'cumulative_percentage' not in dict(stage_form.fields['amount_method'].choices)
assert stage_form.fields['receivable_date'].required
missing = RuleForm(data={**data, 'receivable_date': ''})
assert not missing.is_valid() and 'receivable_date' in missing.errors
invalid = RuleForm(data={**data, 'receivable_date': '2026-02-30'})
assert not invalid.is_valid() and 'receivable_date' in invalid.errors
print('PASS: complete production date forms, stale-field normalization and unchanged recurring forms')

# DRF merged PATCH validation; writes to obsolete event endpoints are rejected.
from rest_framework import serializers
api_globals = dict(serializers=serializers, __package__='netbox_contract.api')
api_tree = ast.parse((ROOT / 'netbox_contract/api/serializers.py').read_text(encoding='utf-8-sig'))
mixin_node = next(n for n in api_tree.body if isinstance(n, ast.ClassDef) and n.name == 'RevenueEngineeringValidationMixin')
exec(compile(ast.Module(body=[mixin_node], type_ignores=[]), '<production-api>', 'exec'), api_globals)
class RuleSerializer(api_globals['RevenueEngineeringValidationMixin'], serializers.ModelSerializer):
    class Meta:
        model = Rule
        fields = '__all__'
patch = RuleSerializer(progress, data={'receivable_date': '2026-02-11'}, partial=True)
assert not patch.is_valid()
patch = RuleSerializer(progress, data={'fixed_amount': '600000'}, partial=True)
assert not patch.is_valid()
create = RuleSerializer(data={**data, 'billing_cycle': '', 'billing_direction': '', 'bill_generation_day': None,
                              'contract_version': version.pk, 'receivable_date': None})
assert not create.is_valid() and 'receivable_date' in create.errors
# Full timeline uses the same dates and amounts as the generation engine.
from netbox_contract.services.revenue_timeline import build_rule_projection_nodes
nodes = build_rule_projection_nodes([line], list(line.billing_rules.all()), today=datetime.date(2026, 1, 1))
assert [n['timeline_date'] for n in nodes] == [datetime.date(2026, m, 10) for m in (1, 2, 3)]
assert [n['current_plan_amount'] for n in nodes] == [D('200000'), D('500000'), D('300000')]
print('PASS: timeline projections use rule dates and fixed/percentage amounts')

# Contract maintenance totals must attach formed rows by rule, without a trigger relation.
helper_names = {'_build_revenue_contract_timeline', '_stage_status_for_amounts', '_format_chinese_datetime',
                '_money_percent', '_safe_rate_value', '_choice_label', '_url_for'}
view_namespace.update(date=datetime.date, datetime=datetime.datetime, timedelta=datetime.timedelta,
                      line_amount=line_amount, ROUND_HALF_UP=ROUND_HALF_UP,
                      calculate_receivable_batches=calculate_receivable_batches)
exec(compile(ast.Module(body=[n for n in view_tree.body if isinstance(n, ast.FunctionDef) and n.name in helper_names],
                        type_ignores=[]), '<production-contract-timeline>', 'exec'), view_namespace)
formed = list(Receivable.objects.filter(contract_line=line, status='active').select_related('bill', 'contract_line'))
chain_rows = [dict(line=r, contract_line=r.contract_line, net_amount=r.net_amount, mapped_amount=D('0'),
                   receipted_amount=D('0'), receivable_date=r.receivable_date, due_date=r.due_date) for r in formed]
timeline = view_namespace['_build_revenue_contract_timeline'](
    contract, list(line.billing_rules.all()), chain_rows, existing_lines=formed, today=datetime.date(2026, 12, 31))
assert timeline['totals']['receivable_total'] == D('1000000'), timeline
assert all(n['line_count'] == 1 and n['date_certainty'] == 'actual' for n in timeline['nodes'])
assert timeline['totals']['planned_amount'] == D('1000000')
print('PASS: contract maintenance timeline links generated date rules and reconciles totals')


# The maintained receivable form exposes SLA only, while its net value is derived.
ReceivableForm = forms.modelform_factory(
    Receivable, form=form_globals['RevenueModelForm'],
    fields=form_globals['_REVENUE_FORM_FIELDS'][Receivable],
)
assert 'sla_deduction' in ReceivableForm().fields
assert 'net_amount' not in ReceivableForm().fields and 'adjusted_amount' not in ReceivableForm().fields
class ReceivableSerializer(api_globals['RevenueEngineeringValidationMixin'], serializers.ModelSerializer):
    class Meta:
        model = Receivable
        fields = '__all__'
assert ReceivableSerializer().fields['net_amount'].read_only
patch = ReceivableSerializer(reopened, data={'sla_deduction': '15000', 'net_amount': '1'}, partial=True)
assert not patch.is_valid() and 'sla_deduction' in patch.errors
print('PASS: receivable form and API expose SLA, derive net amounts and synchronize bill totals')

# Order details include rules only from their linked contract lines, even before billing.
from types import SimpleNamespace
from django.db.models import Sum
from netbox_contract.services.revenue_rule_details import build_rule_detail_sections

Order = namespace['RevenueOrder']
order = Order.objects.create(contract=contract, project=project, order_code='ORDER-DETAIL')
other_order = Order.objects.create(contract=contract, project=project, order_code='OTHER-ORDER')
empty_order = Order.objects.create(contract=contract, project=project, order_code='EMPTY-ORDER')
Line.objects.filter(pk=line.pk).update(revenue_order=order)
Line.objects.filter(pk=unit_line.pk).update(revenue_order=other_order)
panel_calls = []


def capture_panel(request, title, table_class, rows, hide_columns):
    panel_calls.append((title, list(rows)))
    return {'title': title}


order_globals = dict(plugin_models=module, Decimal=D, Sum=Sum, line_amount=line_amount,
                     build_rule_detail_sections=build_rule_detail_sections,
                     _make_revenue_panel=capture_panel,
                     tables=SimpleNamespace(RevenueContractLineListTable=object,
                                            RevenueReceivableLineListTable=object))
exec(compile(ast.Module(body=[n for n in view_tree.body if isinstance(n, ast.FunctionDef)
                             and n.name in ('_revenue_order_context', '_sum_amount')],
                        type_ignores=[]), '<production-order-context>', 'exec'), order_globals)
context = order_globals['_revenue_order_context'](None, order)
panel = next(p for p in context['revenue_related_panels'] if p.get('kind') == 'billing_rules')
assert [g['contract_line'].pk for g in panel['rule_groups']] == [line.pk]
visible_ids = {entry['rule'].pk for g in panel['rule_groups']
               for section in g['rule_sections'] for entry in section['entries']}
assert visible_ids == set(line.billing_rules.values_list('pk', flat=True))
assert visible_ids.isdisjoint(unit_line.billing_rules.values_list('pk', flat=True))
other_context = order_globals['_revenue_order_context'](None, other_order)
other_panel = next(p for p in other_context['revenue_related_panels'] if p.get('kind') == 'billing_rules')
assert other_panel['rule_groups'][0]['rule_sections'], 'Rules must be visible without receivables'
empty_context = order_globals['_revenue_order_context'](None, empty_order)
assert next(p for p in empty_context['revenue_related_panels'] if p.get('kind') == 'billing_rules')['rule_groups'] == []
print('PASS: order details load linked billing rules, exclude other orders and handle empty orders')

# Version PDF uploads use the production form, storage and permission-filtered response.
import importlib.util
from tempfile import TemporaryDirectory
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.test import override_settings
from django.views import View
from django.db.migrations.state import ModelState, ProjectState

version_form_node = next(n for n in forms_tree.body if isinstance(n, ast.ClassDef)
                         and n.name == 'RevenueContractVersionForm')
exec(compile(ast.Module(body=[version_form_node], type_ignores=[]), '<production-version-form>', 'exec'), form_globals)
VersionForm = form_globals['RevenueContractVersionForm']
version_data = dict(contract=contract.pk, version_code=version.version_code, change_type='original',
                    start_date=version.start_date.isoformat(), status=version.status,
                    attachment_name='签署合同')
pdf_bytes = b'%PDF-1.4\n%%EOF\n'
with TemporaryDirectory(dir=ROOT / 'artifacts') as media_root, override_settings(MEDIA_ROOT=media_root):
    assert Path(media_root).resolve().is_relative_to((ROOT / 'artifacts').resolve())
    upload = SimpleUploadedFile('contract.PDF', pdf_bytes, content_type='application/pdf')
    form = VersionForm(data=version_data, files={'attachment': upload}, instance=Version.objects.get(pk=version.pk))
    assert form.is_valid(), form.errors
    assert form.fields['attachment'].widget.attrs['accept'] == '.pdf,application/pdf'
    saved_version = form.save()
    assert Version.objects.get(pk=version.pk).attachment_name == '签署合同'
    assert list(form.fields).index('attachment_name') < list(form.fields).index('attachment')
    assert saved_version.attachment.name.startswith('netbox_contract/revenue_versions/')
    assert saved_version.attachment.storage.exists(saved_version.attachment.name)
    assert saved_version.attachment.open('rb').read() == pdf_bytes
    saved_version.attachment.close()
    for filename, content in (('fake.pdf', b'not a PDF'), ('wrong.txt', pdf_bytes)):
        invalid_form = VersionForm(data=version_data,
            files={'attachment': SimpleUploadedFile(filename, content)}, instance=Version.objects.get(pk=version.pk))
        assert not invalid_form.is_valid() and 'attachment' in invalid_form.errors
    retained = VersionForm(data=version_data, instance=Version.objects.get(pk=version.pk))
    assert retained.is_valid(), retained.errors
    assert retained.save().attachment.name == saved_version.attachment.name
    rename_form = VersionForm(data={**version_data, 'attachment_name': '合同正式签署版'},
                              instance=Version.objects.get(pk=version.pk))
    assert rename_form.is_valid(), rename_form.errors
    renamed = rename_form.save()
    assert renamed.attachment_name == '合同正式签署版'
    assert renamed.attachment.name == saved_version.attachment.name
    attachment_html = str(retained['attachment'])
    for label in ('当前附件', '更换附件', '清除附件'):
        assert label in attachment_html, attachment_html
    for label in ('Currently:', 'Change:', '>Clear<'):
        assert label not in attachment_html, attachment_html

    class RestrictedVersions:
        def restrict(self, user, action):
            assert action == 'view'
            return Version.objects.filter(pk__in=user.allowed_ids)

    attachment_node = next(n for n in view_tree.body if isinstance(n, ast.ClassDef)
                           and n.name == 'RevenueContractVersionAttachmentView')
    attachment_globals = dict(plugin_models=module, ObjectPermissionRequiredMixin=type('Mixin', (), {}),
                              View=View, FileResponse=FileResponse, Http404=Http404,
                              get_object_or_404=get_object_or_404)
    exec(compile(ast.Module(body=[attachment_node], type_ignores=[]), '<production-attachment-view>', 'exec'), attachment_globals)
    viewer = attachment_globals['RevenueContractVersionAttachmentView']()
    viewer.queryset = RestrictedVersions()
    assert viewer.get_required_permission() == 'netbox_contract.view_revenuecontractversion'
    request = SimpleNamespace(user=SimpleNamespace(allowed_ids=[version.pk]))
    response = viewer.get(request, version.pk)
    assert response['Content-Type'] == 'application/pdf'
    assert response['Content-Disposition'].startswith('inline;')
    assert response['X-Frame-Options'] == 'SAMEORIGIN'
    assert b''.join(response.streaming_content) == pdf_bytes
    response.close()
    try:
        viewer.get(SimpleNamespace(user=SimpleNamespace(allowed_ids=[])), version.pk)
    except Http404:
        pass
    else:
        raise AssertionError('Unpermitted version attachment was readable')
    clear_form = VersionForm(data={**version_data, 'attachment-clear': 'on'}, instance=Version.objects.get(pk=version.pk))
    assert clear_form.is_valid(), clear_form.errors
    assert not clear_form.save().attachment
    try:
        viewer.get(request, version.pk)
    except Http404:
        pass
    else:
        raise AssertionError('Missing attachment did not return 404')

state = ProjectState()
state.add_model(ModelState('netbox_contract', 'RevenueContractVersion', [
    ('id', models.AutoField(primary_key=True)), ('version_code', models.CharField(max_length=50)),
], options={'db_table': 'version_attachment_migration_check'}))
with connection.schema_editor() as editor:
    editor.create_model(state.apps.get_model('netbox_contract', 'RevenueContractVersion'))
old_version = state.apps.get_model('netbox_contract', 'RevenueContractVersion').objects.create(version_code='existing')
spec = importlib.util.spec_from_file_location('attachment_migration', ROOT / 'netbox_contract/migrations/0067_revenuecontractversion_attachment.py')
migration_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration_module)
migration = migration_module.Migration('0067', 'netbox_contract')
with connection.schema_editor() as editor:
    final = migration.apply(state.clone(), editor)
migrated_model = final.apps.get_model('netbox_contract', 'RevenueContractVersion')
assert not migrated_model.objects.get(pk=old_version.pk).attachment
assert migrated_model._meta.get_field('attachment').deconstruct()[3] == Version._meta.get_field('attachment').deconstruct()[3]
with connection.schema_editor() as editor:
    migration.unapply(state, editor)
assert state.apps.get_model('netbox_contract', 'RevenueContractVersion').objects.get(pk=old_version.pk).version_code == 'existing'
print('PASS: version PDF upload/retention/clear, invalid files, inline authorized preview and reversible 0067 migration')

order_form_node = next(n for n in forms_tree.body if isinstance(n, ast.ClassDef) and n.name == 'RevenueOrderForm')
exec(compile(ast.Module(body=[order_form_node], type_ignores=[]), '<production-order-form>', 'exec'), form_globals)
OrderForm = form_globals['RevenueOrderForm']
order_data = dict(order_code=order.order_code, contract=contract.pk, project=project.pk,
                  amount='0', status='draft', source_system='REVENUE_SYS', attachment_name='开工单扫描件')
with TemporaryDirectory(dir=ROOT / 'artifacts') as media_root, override_settings(MEDIA_ROOT=media_root):
    assert Path(media_root).resolve().is_relative_to((ROOT / 'artifacts').resolve())
    form = OrderForm(data=order_data, files={'attachment': SimpleUploadedFile('order.pdf', pdf_bytes)},
                     instance=Order.objects.get(pk=order.pk))
    assert form.is_valid(), form.errors
    assert form.fields['attachment'].widget.attrs['accept'] == '.pdf,application/pdf'
    saved_order = form.save()
    assert Order.objects.get(pk=order.pk).attachment_name == '开工单扫描件'
    assert list(form.fields).index('attachment_name') < list(form.fields).index('attachment')
    assert saved_order.attachment.name.startswith('netbox_contract/revenue_orders/')
    retained = OrderForm(data=order_data, instance=Order.objects.get(pk=order.pk))
    assert retained.is_valid(), retained.errors
    assert retained.save().attachment.name == saved_order.attachment.name
    attachment_html = str(retained['attachment'])
    assert '当前附件' in attachment_html and '更换附件' in attachment_html and '清除附件' in attachment_html
    assert 'Currently:' not in attachment_html and 'Change:' not in attachment_html
    for filename, content in (('fake.pdf', b'not a PDF'), ('wrong.txt', pdf_bytes)):
        form = OrderForm(data=order_data, files={'attachment': SimpleUploadedFile(filename, content)},
                         instance=Order.objects.get(pk=order.pk))
        assert not form.is_valid() and 'attachment' in form.errors
    replacement = OrderForm(data=order_data,
        files={'attachment': SimpleUploadedFile('replacement.pdf', pdf_bytes + b'\nreplacement')},
        instance=Order.objects.get(pk=order.pk))
    assert replacement.is_valid(), replacement.errors
    assert replacement.save().attachment.name != saved_order.attachment.name

    class RestrictedOrders:
        def restrict(self, user, action):
            assert action == 'view'
            return Order.objects.filter(pk__in=user.allowed_ids)

    attachment_node = next(n for n in view_tree.body if isinstance(n, ast.ClassDef)
                           and n.name == 'RevenueOrderAttachmentView')
    exec(compile(ast.Module(body=[attachment_node], type_ignores=[]), '<production-order-attachment>', 'exec'), attachment_globals)
    viewer = attachment_globals['RevenueOrderAttachmentView']()
    viewer.queryset = RestrictedOrders()
    assert viewer.get_required_permission() == 'netbox_contract.view_revenueorder'
    request = SimpleNamespace(user=SimpleNamespace(allowed_ids=[order.pk]))
    response = viewer.get(request, order.pk)
    assert response['Content-Type'] == 'application/pdf'
    assert response['Content-Disposition'].startswith('inline;')
    assert response['X-Frame-Options'] == 'SAMEORIGIN'
    assert b''.join(response.streaming_content) == pdf_bytes + b'\nreplacement'
    response.close()
    for request_ids, target_pk in (([], order.pk), ([order.pk], other_order.pk)):
        try:
            viewer.get(SimpleNamespace(user=SimpleNamespace(allowed_ids=request_ids)), target_pk)
        except Http404:
            pass
        else:
            raise AssertionError('Unpermitted order attachment was readable')
    clear_form = OrderForm(data={**order_data, 'attachment-clear': 'on'}, instance=Order.objects.get(pk=order.pk))
    assert clear_form.is_valid(), clear_form.errors
    assert not clear_form.save().attachment
    try:
        viewer.get(request, order.pk)
    except Http404:
        pass
    else:
        raise AssertionError('Missing order attachment did not return 404')

state = ProjectState()
state.add_model(ModelState('netbox_contract', 'RevenueOrder', [
    ('id', models.AutoField(primary_key=True)), ('order_code', models.CharField(max_length=100)),
], options={'db_table': 'order_attachment_migration_check'}))
old_model = state.apps.get_model('netbox_contract', 'RevenueOrder')
with connection.schema_editor() as editor:
    editor.create_model(old_model)
old_order = old_model.objects.create(order_code='existing-order')
spec = importlib.util.spec_from_file_location('order_attachment_migration', ROOT / 'netbox_contract/migrations/0068_revenueorder_attachment.py')
migration_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration_module)
migration = migration_module.Migration('0068', 'netbox_contract')
with connection.schema_editor() as editor:
    final = migration.apply(state.clone(), editor)
migrated_model = final.apps.get_model('netbox_contract', 'RevenueOrder')
assert not migrated_model.objects.get(pk=old_order.pk).attachment
assert migrated_model._meta.get_field('attachment').deconstruct()[3] == Order._meta.get_field('attachment').deconstruct()[3]
with connection.schema_editor() as editor:
    migration.unapply(state, editor)
assert old_model.objects.get(pk=old_order.pk).order_code == 'existing-order'
print('PASS: order PDF upload/replace/retain/clear, invalid files, authorized inline preview and reversible 0068 migration')

# Aggregate direct PDF fields and optional attachment-plugin files with object scopes.
from netbox_contract.services import revenue_attachments as attachment_service


class AttachmentSourceType(models.Model):
    app_label = models.CharField(max_length=100)
    model = models.CharField(max_length=100)

    class Meta:
        app_label = 'netbox_contract'


class ScopedAttachment(models.Model):
    object_type = models.ForeignKey(AttachmentSourceType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    file = models.FileField()
    name = models.CharField(max_length=100)

    class Meta:
        app_label = 'netbox_contract'


class SharedAttachment(models.Model):
    file = models.FileField()
    name = models.CharField(max_length=100)

    class Meta:
        app_label = 'netbox_contract'


class AttachmentAssignment(models.Model):
    attachment = models.ForeignKey(SharedAttachment, on_delete=models.CASCADE,
                                   related_name='attachment_assignments')
    object_type = models.ForeignKey(AttachmentSourceType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()

    class Meta:
        app_label = 'netbox_contract'


with connection.schema_editor() as editor:
    editor.create_model(AttachmentSourceType)
    editor.create_model(ScopedAttachment)
    editor.create_model(SharedAttachment)
    editor.create_model(AttachmentAssignment)
Version.objects.filter(pk=version.pk).update(attachment='versions/version.pdf')
Order.objects.filter(pk=order.pk).update(attachment='orders/order.pdf')
hidden_version = Version.objects.create(contract=contract, version_code='hidden', status='draft',
                                        start_date=datetime.date(2026, 1, 1), attachment='versions/hidden.pdf')
foreign_contract = Contract.objects.create(contract_code='FOREIGN', customer=customer,
                                           start_date=datetime.date(2026, 1, 1), sign_date=datetime.date(2026, 1, 1))
foreign_order = Order.objects.create(contract=foreign_contract, project=project, order_code='FOREIGN',
                                     attachment='orders/foreign.pdf')
plugin_items = []
for obj in (contract, version, order, hidden_version, foreign_order):
    source_type, _ = AttachmentSourceType.objects.get_or_create(
        app_label=obj._meta.app_label, model=obj._meta.model_name)
    plugin_items.append(ScopedAttachment.objects.create(object_type=source_type, object_id=obj.pk,
                        file=f'plugin/{obj._meta.model_name}-{obj.pk}.pdf', name=f'File {obj.pk}'))
user = SimpleNamespace(allowed={
    'revenuecontractversion': [version.pk], 'revenueorder': [order.pk, foreign_order.pk],
    'scopedattachment': [obj.pk for obj in plugin_items],
})
queryset_class = models.QuerySet
original_restrict = getattr(queryset_class, 'restrict', None)


def restrict_attachment_scope(self, user, action):
    assert action == 'view'
    return self.filter(pk__in=user.allowed.get(self.model._meta.model_name, []))


queryset_class.restrict = restrict_attachment_scope
original_model = attachment_service.attachment_model
original_reverse = attachment_service.reverse
attachment_service.reverse = lambda name, args: '/' + name.split(':')[-1] + '/' + '/'.join(map(str, args)) + '/'
try:
    attachment_service.attachment_model = lambda: None
    rows = attachment_service.contract_attachment_rows(contract, user)
    assert {r['filename'] for r in rows} == {'version.pdf', 'order.pdf'}
    assert {r['name'] for r in rows} == {'签署合同', '开工单扫描件'}
    # Names can be edited independently; blank names fall back to the stored filename.
    Version.objects.filter(pk=version.pk).update(attachment_name='')
    Order.objects.filter(pk=order.pk).update(attachment_name='更新后的开工单名称')
    rows = attachment_service.contract_attachment_rows(contract, user)
    assert {r['name'] for r in rows} == {'version.pdf', '更新后的开工单名称'}
    attachment_service.attachment_model = lambda: ScopedAttachment
    rows = attachment_service.contract_attachment_rows(contract, user)
    assert len(rows) == 5
    assert {r['source_type'] for r in rows} == {'合同', '合同版本', '订单/开工单'}
    assert all(r['can_preview'] for r in rows)
    assert {r['plugin_attachment_id'] for r in rows if r['plugin_attachment_id']} == {obj.pk for obj in plugin_items[:3]}
    user.allowed['scopedattachment'] = [plugin_items[0].pk]
    assert len(attachment_service.contract_attachment_rows(contract, user)) == 3
    # The aggregate preview must apply the same contract and file scopes.
    preview_node = next(n for n in view_tree.body if isinstance(n, ast.ClassDef)
                        and n.name == 'RevenueContractAttachmentPreviewView')
    preview_globals = dict(attachment_globals, contract_attachment_rows=attachment_service.contract_attachment_rows)
    exec(compile(ast.Module(body=[preview_node], type_ignores=[]), '<aggregate-preview>', 'exec'), preview_globals)
    previewer = preview_globals['RevenueContractAttachmentPreviewView']()
    user.allowed['revenuecontract'] = [contract.pk]
    request = SimpleNamespace(user=user)
    assert previewer.get_required_permission() == 'netbox_contract.view_revenuecontract'
    with TemporaryDirectory(dir=ROOT / 'artifacts') as media_root, override_settings(MEDIA_ROOT=media_root):
        assert Path(media_root).resolve().is_relative_to((ROOT / 'artifacts').resolve())
        from django.core.files.base import ContentFile
        uploaded = plugin_items[0]
        uploaded.file.save('contract.pdf', ContentFile(pdf_bytes), save=True)
        response = previewer.get(request, contract.pk, uploaded.pk)
        assert response['Content-Type'] == 'application/pdf'
        assert response['Content-Disposition'].startswith('inline;')
        assert b''.join(response.streaming_content) == pdf_bytes
        response.close()
        uploaded.file.save('contract.docx', ContentFile(b'document'), save=True)
        response = previewer.get(request, contract.pk, uploaded.pk)
        assert response['Content-Disposition'].startswith('attachment;')
        assert b''.join(response.streaming_content) == b'document'
        response.close()
    for target_contract, target_file in ((contract.pk, plugin_items[2].pk),
                                          (contract.pk, plugin_items[-1].pk),
                                          (foreign_contract.pk, plugin_items[0].pk)):
        try:
            previewer.get(request, target_contract, target_file)
        except Http404:
            pass
        else:
            raise AssertionError('Aggregate preview exposed an unpermitted attachment')
    # Current plugin schema: the attachment has no object_id/object_type fields.
    shared = SharedAttachment.objects.create(file='shared/shared.pdf', name='Shared PDF')
    links = []
    for obj in (contract, version, order, hidden_version, foreign_order):
        source_type = AttachmentSourceType.objects.get(app_label=obj._meta.app_label,
                                                       model=obj._meta.model_name)
        links.append(AttachmentAssignment.objects.create(attachment=shared, object_type=source_type,
                                                         object_id=obj.pk))
    user.allowed['sharedattachment'] = [shared.pk]
    user.allowed['attachmentassignment'] = [link.pk for link in links]
    attachment_service.attachment_model = lambda: SharedAttachment
    rows = attachment_service.contract_attachment_rows(contract, user)
    assert len(rows) == 5, rows
    shared_rows = [row for row in rows if row['plugin_attachment_id'] == shared.pk]
    assert len(shared_rows) == 3
    assert {row['source_type'] for row in shared_rows} == {'合同', '合同版本', '订单/开工单'}
    user.allowed['attachmentassignment'] = [links[0].pk]
    assert len(attachment_service.contract_attachment_rows(contract, user)) == 3
    user.allowed['sharedattachment'] = []
    assert len(attachment_service.contract_attachment_rows(contract, user)) == 2
    try:
        previewer.get(request, contract.pk, shared.pk)
    except Http404:
        pass
    else:
        raise AssertionError('Hidden shared attachment was previewable')
finally:
    attachment_service.attachment_model = original_model
    attachment_service.reverse = original_reverse
    if original_restrict is None:
        del queryset_class.restrict
    else:
        queryset_class.restrict = original_restrict
print('PASS: aggregate attachment sources, optional plugin, object permissions and cross-contract preview isolation')

state = ProjectState()
for model_name in ('RevenueContractVersion', 'RevenueOrder'):
    state.add_model(ModelState('netbox_contract', model_name, [
        ('id', models.AutoField(primary_key=True)), ('attachment', models.FileField(blank=True)),
    ], options={'db_table': model_name.lower() + '_attachment_name_check'}))
    old_model = state.apps.get_model('netbox_contract', model_name)
    with connection.schema_editor() as editor:
        editor.create_model(old_model)
    old_model.objects.create(attachment='existing.pdf')
spec = importlib.util.spec_from_file_location('attachment_names_migration', ROOT / 'netbox_contract/migrations/0069_revenue_attachment_names.py')
migration_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration_module)
migration = migration_module.Migration('0069', 'netbox_contract')
with connection.schema_editor() as editor:
    final = migration.apply(state.clone(), editor)
for model_name in ('RevenueContractVersion', 'RevenueOrder'):
    migrated_model = final.apps.get_model('netbox_contract', model_name)
    existing = migrated_model.objects.get()
    assert existing.attachment.name == 'existing.pdf' and existing.attachment_name == ''
    assert migrated_model._meta.get_field('attachment_name').deconstruct()[3] == namespace[model_name]._meta.get_field('attachment_name').deconstruct()[3]
with connection.schema_editor() as editor:
    migration.unapply(state, editor)
for model_name in ('RevenueContractVersion', 'RevenueOrder'):
    assert state.apps.get_model('netbox_contract', model_name).objects.get().attachment.name == 'existing.pdf'
print('PASS: reversible 0069 adds optional attachment names and preserves existing file references')
