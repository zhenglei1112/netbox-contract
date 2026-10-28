"""Verify the SLA-only receivable schema and database amount constraints."""

import importlib.util
from pathlib import Path

import django
from django.conf import settings

settings.configure(INSTALLED_APPS=[], DATABASES={
    'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'},
})
django.setup()

from django.db import connection, IntegrityError, models, transaction
from django.db.migrations.state import ModelState, ProjectState

state = ProjectState()
for name in ('RevenueReceivableBill', 'RevenueReceivableLine'):
    state.add_model(ModelState('netbox_contract', name, [
        ('id', models.AutoField(primary_key=True)),
        *[(field, models.DecimalField(max_digits=14, decimal_places=2, default=0))
          for field in ('amount', 'adjusted_amount', 'net_amount')],
    ]))
state.add_model(ModelState('netbox_contract', 'RevenueAdjustmentRecord', [
    ('id', models.AutoField(primary_key=True)),
    ('receivable_line', models.ForeignKey('netbox_contract.RevenueReceivableLine', on_delete=models.PROTECT)),
]))
with connection.schema_editor() as editor:
    for model in state.apps.get_models():
        editor.create_model(model)

path = Path(__file__).resolve().parents[1] / 'netbox_contract/migrations/0066_sla_deduction_remove_adjustments.py'
spec = importlib.util.spec_from_file_location('sla_migration', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
with connection.schema_editor() as editor:
    final = module.Migration('0066', 'netbox_contract').apply(state.clone(), editor)
assert ('netbox_contract', 'revenueadjustmentrecord') not in final.models
assert 'netbox_contract_revenueadjustmentrecord' not in connection.introspection.table_names()
for name in ('RevenueReceivableBill', 'RevenueReceivableLine'):
    model = final.apps.get_model('netbox_contract', name)
    assert 'adjusted_amount' not in {field.name for field in model._meta.fields}
    assert not model._meta.get_field('net_amount').editable
    for deduction, net in ((0, 100), (20, 80), (100, 0)):
        model.objects.create(amount=100, sla_deduction=deduction, net_amount=net)
    for deduction, net in ((-1, 101), (101, -1), (20, 100)):
        try:
            with transaction.atomic():
                model.objects.create(amount=100, sla_deduction=deduction, net_amount=net)
        except IntegrityError:
            pass
        else:
            raise AssertionError((name, deduction, net))
connection.check_constraints()
print('PASS: adjustment table removed; SLA bounds and net formula enforced by the database')
