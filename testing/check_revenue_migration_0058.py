"""Exercise the actual 0058 operations on a minimal historical SQLite schema."""
import importlib.util
from pathlib import Path

from django.conf import settings

settings.configure(INSTALLED_APPS=[], DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}})
import django
django.setup()
from django.db import connection, models
from django.db.migrations.state import ModelState, ProjectState

path = Path(__file__).resolve().parents[1] / 'netbox_contract/migrations/0058_remove_revenue_receivable_plan_and_upgrade_billing_rules.py'
spec = importlib.util.spec_from_file_location('migration_0058', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def fk(name, null=False):
    return models.ForeignKey('netbox_contract.' + name, on_delete=models.CASCADE, null=null)


def initial_state():
    state = ProjectState()
    def add(name, fields, constraints=()):
        state.add_model(ModelState('netbox_contract', name,
                                  [('id', models.AutoField(primary_key=True)), *fields],
                                  {'constraints': list(constraints)}))
    add('RevenueContractLine', [])
    add('RevenueBillingRule', [('contract_line', fk('RevenueContractLine'))])
    add('RevenueReceivablePlan', [('billing_rule', fk('RevenueBillingRule')), ('contract_line', fk('RevenueContractLine'))])
    add('RevenueReceivablePlanVersion', [('plan', fk('RevenueReceivablePlan'))])
    add('RevenueTriggerRecord', [
        ('plan', fk('RevenueReceivablePlan', True)), ('plan_version', fk('RevenueReceivablePlanVersion', True)),
        ('billing_rule', fk('RevenueBillingRule', True)), ('actual_trigger_date', models.DateField()),
        ('created', models.DateTimeField(null=True)), ('status', models.CharField(max_length=50, default='confirmed')),
    ], [models.CheckConstraint(condition=models.Q(plan__isnull=False) | models.Q(billing_rule__isnull=False), name='revenue_trigger_requires_target')])
    add('RevenueReceivableLine', [('receivable_plan', fk('RevenueReceivablePlan', True)),
                                 ('idempotent_key', models.CharField(max_length=255, unique=True))])
    add('RevenueAdjustmentRecord', [('plan', fk('RevenueReceivablePlan', True)), ('receivable_line', fk('RevenueReceivableLine', True))],
        [models.CheckConstraint(condition=models.Q(plan__isnull=False) | models.Q(receivable_line__isnull=False), name='revenue_adjustment_has_target')])
    add('RevenueBillingSegment', [])
    return state


def run(scenario):
    state = initial_state()
    with connection.schema_editor() as editor:
        for model in state.apps.get_models():
            editor.create_model(model)
    get = lambda name: state.apps.get_model('netbox_contract', name)
    if scenario != 'empty':
        get('RevenueContractLine').objects.create(pk=26)
        get('RevenueBillingRule').objects.create(pk=30, contract_line_id=26)
        get('RevenueReceivablePlan').objects.create(pk=40, billing_rule_id=30, contract_line_id=26)
        for key, rule in [(51, 30), (52, None)]:
            get('RevenueTriggerRecord').objects.create(pk=key, plan_id=40, billing_rule_id=rule, actual_trigger_date='2026-08-01')
        get('RevenueReceivableLine').objects.create(pk=60, receivable_plan_id=40, idempotent_key='legacy-key')
        get('RevenueAdjustmentRecord').objects.create(pk=70, plan_id=40)
        if scenario == 'ambiguous':
            get('RevenueReceivableLine').objects.create(pk=61, receivable_plan_id=40, idempotent_key='second-key')
    try:
        with connection.schema_editor() as editor:
            final = module.Migration('0058', 'netbox_contract').apply(state, editor)
    except RuntimeError as exc:
        assert scenario == 'ambiguous' and 'adjustment 70' in str(exc), str(exc)
        assert get('RevenueReceivablePlan').objects.count() == 1
        assert get('RevenueAdjustmentRecord').objects.get(pk=70).receivable_line_id is None
        assert 'contract_line_id' not in {c.name for c in connection.introspection.get_table_description(connection.cursor(), 'netbox_contract_revenuetriggerrecord')}
        print('ambiguous: transaction rolled back, legacy data retained')
        return
    assert scenario != 'ambiguous'
    if scenario != 'empty':
        Trigger = final.apps.get_model('netbox_contract', 'RevenueTriggerRecord')
        assert list(Trigger.objects.order_by('pk').values_list('contract_line_id', 'billing_rule_id', 'event_code')) == [
            (26, 30, 'legacy-trigger-51'), (26, 30, 'legacy-trigger-52')]
        assert final.apps.get_model('netbox_contract', 'RevenueAdjustmentRecord').objects.get(pk=70).receivable_line_id == 60
    connection.check_constraints()
    print(scenario + ': full migration applied successfully')


if __name__ == '__main__':
    import sys
    run(sys.argv[1])
