"""Apply and reverse the trigger-removal schema migration on empty SQLite tables."""

import importlib.util
from pathlib import Path

import django
from django.conf import settings

if not settings.configured:
    settings.configure(
        INSTALLED_APPS=[],
        DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
    )
    django.setup()

from django.db import connection, models
from django.db.migrations.state import ModelState, ProjectState

state = ProjectState()
state.add_model(ModelState('netbox_contract', 'RevenueBillingRule', [
    ('id', models.AutoField(primary_key=True)),
    *[(name, models.CharField(max_length=100, blank=True)) for name in (
        'trigger_event', 'custom_trigger_name', 'stage_amount_mode', 'amount_method',
    )],
    ('trigger_offset_days', models.PositiveIntegerField(default=0)),
]))
state.add_model(ModelState('netbox_contract', 'RevenueTriggerRecord', [
    ('id', models.AutoField(primary_key=True)),
    ('billing_rule', models.ForeignKey('netbox_contract.RevenueBillingRule', on_delete=models.CASCADE)),
]))
state.add_model(ModelState('netbox_contract', 'RevenueReceivableLine', [
    ('id', models.AutoField(primary_key=True)),
    ('trigger_record', models.ForeignKey(
        'netbox_contract.RevenueTriggerRecord', on_delete=models.PROTECT, null=True,
    )),
]))
with connection.schema_editor() as editor:
    for model in state.apps.get_models():
        editor.create_model(model)

path = Path(__file__).resolve().parents[1] / 'netbox_contract/migrations/0065_remove_revenue_trigger_records.py'
spec = importlib.util.spec_from_file_location('trigger_removal_migration', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
migration = module.Migration('0065', 'netbox_contract')
with connection.schema_editor() as editor:
    final = migration.apply(state.clone(), editor)

assert ('netbox_contract', 'revenuetriggerrecord') not in final.models
assert 'netbox_contract_revenuetriggerrecord' not in connection.introspection.table_names()
assert 'trigger_record' not in final.models[('netbox_contract', 'revenuereceivableline')].fields
rule = final.apps.get_model('netbox_contract', 'RevenueBillingRule')
assert set(rule._meta.fields[i].name for i in range(len(rule._meta.fields))) == {'id', 'amount_method'}
assert dict(rule._meta.get_field('amount_method').choices) == {
    'recurring': '周期单价数量', 'fixed': '固定金额', 'percentage': '本次比例',
}
connection.check_constraints()
with connection.schema_editor() as editor:
    migration.unapply(state, editor)
assert 'netbox_contract_revenuetriggerrecord' in connection.introspection.table_names()
print('PASS: trigger table, relation and rule fields removed; empty schema rollback succeeds')
