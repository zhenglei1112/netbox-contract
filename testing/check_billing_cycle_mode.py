"""Verify migration 0061 and production model validation on isolated SQLite."""

import ast
import copy
import datetime
import importlib.util
from pathlib import Path

import django
from django.conf import settings

settings.configure(INSTALLED_APPS=[], USE_I18N=False,
                   DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}})
django.setup()

from django.core.exceptions import ValidationError  # noqa: E402
from django.db import connection, models  # noqa: E402
from django.db.migrations.state import ModelState, ProjectState  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
state = ProjectState()
state.add_model(ModelState('netbox_contract', 'RevenueContractLine', [
    ('id', models.AutoField(primary_key=True)),
    ('valid_from', models.DateField()), ('valid_to', models.DateField(null=True)),
]))
state.add_model(ModelState('netbox_contract', 'RevenueBillingRule', [
    ('id', models.AutoField(primary_key=True)),
    ('contract_line', models.ForeignKey('netbox_contract.RevenueContractLine', on_delete=models.CASCADE,
                                       related_name='billing_rules')),
    *[(name, models.CharField(max_length=50, default=value)) for name, value in {
        'rule_type': 'recurring', 'billing_cycle': 'month', 'billing_direction': 'postpay',
         'status': 'effective', 
    }.items()],
    ('is_active', models.BooleanField(default=True)),
    ('bill_generation_day', models.IntegerField(default=15, null=True)),
    ('billing_month_offset', models.IntegerField(null=True)),
    ('is_month_end', models.BooleanField(default=False)),
    ('payment_term_days', models.IntegerField(default=30)),
    ('valid_from', models.DateField(null=True)), ('valid_to', models.DateField(null=True)),
]))
state.add_model(ModelState('netbox_contract', 'RevenueReceivableLine', [
    ('id', models.AutoField(primary_key=True)), ('status', models.CharField(max_length=50, default='active')),
]))
state.add_model(ModelState('netbox_contract', 'RevenueBillingSegment', [
    ('id', models.AutoField(primary_key=True)),
    ('billing_rule', models.ForeignKey('netbox_contract.RevenueBillingRule', on_delete=models.CASCADE,
                                      related_name='billing_segments')),
    ('receivable_line', models.ForeignKey('netbox_contract.RevenueReceivableLine', on_delete=models.CASCADE)),
]))
with connection.schema_editor() as editor:
    for model in state.apps.get_models():
        editor.create_model(model)
Line = state.apps.get_model('netbox_contract', 'RevenueContractLine')
Rule = state.apps.get_model('netbox_contract', 'RevenueBillingRule')
service = Line.objects.create(valid_from=datetime.date(2026, 1, 15))
Rule.objects.create(pk=21, contract_line=service)
path = ROOT / 'netbox_contract/migrations/0061_revenue_billing_cycle_mode.py'
spec = importlib.util.spec_from_file_location('migration_0061', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
migration = module.Migration('0061', 'netbox_contract')
with connection.schema_editor() as editor:
    final = migration.apply(state, editor)
Line = final.apps.get_model('netbox_contract', 'RevenueContractLine')
Rule = final.apps.get_model('netbox_contract', 'RevenueBillingRule')
Segment = final.apps.get_model('netbox_contract', 'RevenueBillingSegment')
Receivable = final.apps.get_model('netbox_contract', 'RevenueReceivableLine')
assert Rule.objects.get(pk=21).billing_cycle_mode == 'calendar'
assert Rule.objects.create(contract_line_id=service.pk).billing_cycle_mode == 'calendar'

# Use production clean bodies with real ORM relationships. Historical models
# have no NetBox base validation, so omit only the super().clean() call.
tree = ast.parse((ROOT / 'netbox_contract/models.py').read_text(encoding='utf-8-sig'))
namespace = {'RevenueBillingRule': Rule, 'RevenueContractLine': Line,
             'ValidationError': ValidationError, '_': lambda value: value, 'datetime': datetime}
for model in (Line, Rule):
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == model.__name__)
    clean = copy.deepcopy(next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == 'clean'))
    # This fixture deliberately models the schema at migration 0061. Engineering
    # guards require 0062 fields and are exercised by check_engineering_pricing.py.
    clean.body = [n for n in clean.body[1:] if not isinstance(n, ast.ImportFrom)
                  and not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
                           and getattr(n.value.func, 'id', '') == 'validate_instance')]
    exec(compile(ast.Module(body=[clean], type_ignores=[]), '<production-clean>', 'exec'), namespace)
    model.clean = namespace['clean']
for name in ('receivable_date', 'fixed_amount', 'milestone_percentage', 'amount_method', 'contract_version_id'):
    setattr(Rule, name, None)
for name in ('contract_version_id', 'contract_id', 'project_id', 'revenue_order_id'):
    setattr(Line, name, None)


def rejected(obj, field=None):
    try:
        obj.clean()
    except ValidationError as exc:
        if field:
            assert field in exc.message_dict, exc
    else:
        raise AssertionError('Expected validation failure')


rule = Rule.objects.get(pk=21)
# Remove the second default rule before testing overlap validation.
Rule.objects.exclude(pk=21).delete()
rule.clean()
rule.billing_cycle_mode = 'invalid'
rejected(rule, 'billing_cycle_mode')
rule.billing_cycle_mode = 'anniversary'
rule.rule_type = 'one_time'
rejected(rule, 'billing_cycle_mode')
rule.rule_type = 'recurring'
rule.clean()
rule.save()
Segment.objects.create(billing_rule=rule, receivable_line=Receivable.objects.create())
rule.billing_cycle_mode = 'calendar'
rejected(rule)
rule.refresh_from_db()
rule.valid_from = datetime.date(2026, 1, 20)
rejected(rule)
service = Line.objects.get(pk=service.pk)
service.valid_from = datetime.date(2026, 1, 16)
rejected(service, 'valid_from')
# Historical billed, inactive rules still protect their anchor.
Rule.objects.filter(pk=21).update(is_active=False)
rejected(service, 'valid_from')
Receivable.objects.update(status='void')
service.clean()
# An explicit rule anchor permits changing the contract item's start.
Receivable.objects.update(status='active')
Rule.objects.filter(pk=21).update(valid_from=datetime.date(2026, 1, 15))
service.clean()
connection.check_constraints()
with connection.schema_editor() as editor:
    migration.unapply(final, editor)
assert Rule.objects.count() == 1
print('Cycle mode: migration defaults/reversal, choices, stage rejection and billed anchor freezes passed.')
