"""Verify the SLA-only receivable schema and database amount constraints."""

import importlib.util
from pathlib import Path
import sys
from decimal import Decimal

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

scenario = sys.argv[1] if len(sys.argv) > 1 else 'populated'
for name in ('RevenueReceivableBill', 'RevenueReceivableLine'):
    model = state.apps.get_model('netbox_contract', name)
    if scenario != 'empty':
        for amount, adjustment, net in ((100, 0, 100), (100, -20, 80), (100, -100, 0),
                                         (0, 0, 0), ('123.45', '-0.01', '123.44')):
            model.objects.create(amount=amount, adjusted_amount=adjustment, net_amount=net)
if scenario.startswith('invalid-'):
    _, model_name, kind = scenario.split('-')
    model = state.apps.get_model('netbox_contract', 'RevenueReceivable' + model_name)
    amount, net = {'negative': (100, -1), 'increase': (100, 101), 'amount': (-1, 0)}[kind]
    invalid = model.objects.create(amount=amount, adjusted_amount=0, net_amount=net)

path = Path(__file__).resolve().parents[1] / 'netbox_contract/migrations/0066_sla_deduction_remove_adjustments.py'
spec = importlib.util.spec_from_file_location('sla_migration', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
try:
    with connection.constraint_checks_disabled(), transaction.atomic():
        with connection.schema_editor() as editor:
            final = module.Migration('0066', 'netbox_contract').apply(state.clone(), editor)
except RuntimeError as error:
    assert scenario.startswith('invalid-'), str(error)
    assert model._meta.label in str(error) and str(invalid.pk) in str(error)
    assert model.objects.get(pk=invalid.pk).net_amount == net
    assert 'netbox_contract_revenueadjustmentrecord' in connection.introspection.table_names()
    for name in ('RevenueReceivableBill', 'RevenueReceivableLine'):
        old_model = state.apps.get_model('netbox_contract', name)
        assert old_model.objects.count() >= 5
        assert old_model.objects.get(pk=2).adjusted_amount == -20
        columns = {col.name for col in connection.introspection.get_table_description(
            connection.cursor(), old_model._meta.db_table)}
        assert 'sla_deduction' not in columns
    print(f'PASS: {scenario} rejected with IDs; transaction preserves original schema and balances')
    sys.exit(0)
assert not scenario.startswith('invalid-'), 'Invalid balances were accepted'
assert ('netbox_contract', 'revenueadjustmentrecord') not in final.models
assert 'netbox_contract_revenueadjustmentrecord' not in connection.introspection.table_names()
for name in ('RevenueReceivableBill', 'RevenueReceivableLine'):
    model = final.apps.get_model('netbox_contract', name)
    assert 'adjusted_amount' not in {field.name for field in model._meta.fields}
    assert not model._meta.get_field('net_amount').editable
    if scenario != 'empty':
        assert list(model.objects.order_by('pk').values_list('amount', 'sla_deduction', 'net_amount')) == [
            (Decimal(str(amount)), Decimal(str(deduction)), Decimal(str(net)))
            for amount, deduction, net in ((100, 0, 100), (100, 20, 80), (100, 100, 0),
                                            (0, 0, 0), ('123.45', '0.01', '123.44'))
        ]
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
