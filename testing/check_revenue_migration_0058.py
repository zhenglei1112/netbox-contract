"""Exercise the actual 0058 operations on a empty SQLite schema."""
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
    with connection.schema_editor() as editor:
        final = module.Migration('0058', 'netbox_contract').apply(state, editor)
    assert ('netbox_contract', 'revenuereceivableplan') not in final.models
    connection.check_constraints()
    print(scenario + ': full migration applied successfully')


if __name__ == '__main__':
    import sys
    run(sys.argv[1])
