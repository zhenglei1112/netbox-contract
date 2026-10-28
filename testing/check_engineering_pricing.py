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
version = Version.objects.create(
    contract=contract, version_code='V1', start_date=datetime.date(2026, 1, 1), status='effective'
)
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
first.bill.save()
first.refresh_from_db()
assert first.status == 'canceled'
assert generate(contract, '2026-01', 'confirmed')['created_lines'] == 1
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
mapping = namespace['RevenueInvoiceMapping'].objects.create(
    receivable_line=reopened, invoice_line=invoice_line, mapped_amount=D('180000'), status='active')
reopened.sla_deduction = D('20000')
reopened.save()
reopened.sla_deduction = D('20000.01')
rejected(reopened.save)
reopened.refresh_from_db()
assert reopened.net_amount == D('180000')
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
reopened.save()
reopened.refresh_from_db()
assert reopened.net_amount == 0
reopened.sla_deduction = D('0')
reopened.save()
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
assert patch.is_valid(), patch.errors
saved = patch.save()
assert saved.net_amount == D('185000')
saved.bill.refresh_from_db()
assert saved.bill.sla_deduction == D('15000') and saved.bill.net_amount == D('185000')
assert not ReceivableSerializer(saved, data={'sla_deduction': '-1'}, partial=True).is_valid()
print('PASS: receivable form and API expose SLA, derive net amounts and synchronize bill totals')
