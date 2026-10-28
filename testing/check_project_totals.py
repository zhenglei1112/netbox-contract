"""Exercise the production totals SQL and properties against an isolated SQLite DB."""

import ast
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
from decimal import Decimal

import django
import django_filters
from django.conf import settings
from django.db import connection, models


ROOT = Path(__file__).resolve().parents[1]
settings.configure(
    INSTALLED_APPS=[], SECRET_KEY='project-totals-test',
    DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
)
django.setup()

package = ModuleType('netbox_contract')
package.__path__ = [str(ROOT / 'netbox_contract')]
sys.modules['netbox_contract'] = package
model_module = ModuleType('netbox_contract.models')
sys.modules[model_module.__name__] = model_module


def make_model(model_name, **fields):
    model = type(model_name, (models.Model,), {
        '__module__': model_module.__name__,
        'Meta': type('Meta', (), {'app_label': 'project_totals_check'}),
        **fields,
    })
    setattr(model_module, model_name, model)
    return model


def fk(model, **kwargs):
    return models.ForeignKey(model, on_delete=models.CASCADE, **kwargs)


def amount():
    return models.DecimalField(max_digits=14, decimal_places=2)


Project = make_model('RevenueProject', name=models.CharField(max_length=100))
Bill = make_model(
    'RevenueReceivableBill', confirm_status=models.CharField(max_length=50), project=fk(Project, null=True),
)
ContractLine = make_model('RevenueContractLine', project=fk(Project, null=True))
Line = make_model(
    'RevenueReceivableLine', bill=fk(Bill), contract_line=fk(ContractLine),
    status=models.CharField(max_length=50), net_amount=amount(),
)
Mapping = make_model(
    'RevenueInvoiceMapping', receivable_line=fk(Line), status=models.CharField(max_length=50), mapped_amount=amount(),
)
Allocation = make_model(
    'RevenueReceiptAllocation', receivable_line=fk(Line),
    status=models.CharField(max_length=50), allocated_amount=amount(),
)
with connection.schema_editor() as editor:
    for model in (Project, Bill, ContractLine, Line, Mapping, Allocation):
        editor.create_model(model)

# Execute the actual property implementations, without importing NetBox dependencies.
tree = ast.parse((ROOT / 'netbox_contract/models.py').read_text(encoding='utf-8-sig'))
project_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'RevenueProject')
properties = [
    node for node in project_class.body
    if isinstance(node, ast.FunctionDef) and node.name.startswith('accumulated_')
]
exec(compile(ast.Module(body=properties, type_ignores=[]), '<project-properties>', 'exec'), model_module.__dict__)
for node in properties:
    setattr(Project, node.name, getattr(model_module, node.name))

spec = importlib.util.spec_from_file_location(
    'netbox_contract.services.revenue_project_totals', ROOT / 'netbox_contract/services/revenue_project_totals.py',
)
service = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = service
spec.loader.exec_module(service)


def expect(project, receivable, invoice, receipt):
    expected = tuple(Decimal(str(value)) for value in (receivable, invoice, receipt))
    # Both unannotated model access and the annotated API/filter path must agree.
    for instance in (project, service.annotate_project_totals(Project.objects.filter(pk=project.pk)).get()):
        actual = tuple(getattr(instance, name) for name in service.PROJECT_TOTAL_LABELS)
        assert actual == expected, (project.pk, actual, expected)


first = Project.objects.create(name='first')
second = Project.objects.create(name='second')
expect(first, 0, 0, 0)
assert Project().accumulated_receivable == 0
try:
    first.accumulated_receivable = Decimal('999')
    raise AssertionError('Calculated total accepted a manual write')
except AttributeError:
    pass

bill = Bill.objects.create(confirm_status='confirmed', project=first)
first_contract_line = ContractLine.objects.create(project=first)
second_contract_line = ContractLine.objects.create(project=first)
line = Line.objects.create(bill=bill, contract_line=first_contract_line, status='active', net_amount=100)
other_line = Line.objects.create(bill=bill, contract_line=second_contract_line, status='active', net_amount=100)
mapping = Mapping.objects.create(receivable_line=line, status='active', mapped_amount=20)
Mapping.objects.create(receivable_line=line, status='active', mapped_amount=30)
Mapping.objects.create(receivable_line=other_line, status='active', mapped_amount=20)
allocation = Allocation.objects.create(receivable_line=line, status='active', allocated_amount=10)
Allocation.objects.create(receivable_line=line, status='active', allocated_amount=5)
Allocation.objects.create(receivable_line=other_line, status='active', allocated_amount=10)

cross_project = Line.objects.create(
    bill=bill, contract_line=ContractLine.objects.create(project=second), status='active', net_amount=400,
)
Mapping.objects.create(receivable_line=cross_project, status='active', mapped_amount=80)
Allocation.objects.create(receivable_line=cross_project, status='active', allocated_amount=60)
for state, line_state in (('draft', 'active'), ('canceled', 'active'), ('confirmed', 'canceled')):
    excluded = Line.objects.create(
        bill=Bill.objects.create(confirm_status=state, project=first),
        contract_line=first_contract_line, status=line_state, net_amount=999,
    )
    Mapping.objects.create(receivable_line=excluded, status='active', mapped_amount=999)
    Allocation.objects.create(receivable_line=excluded, status='active', allocated_amount=999)
Mapping.objects.create(receivable_line=line, status='canceled', mapped_amount=999)
Allocation.objects.create(receivable_line=line, status='canceled', allocated_amount=999)
expect(first, 200, 70, 25)
expect(second, 400, 80, 60)

Mapping.objects.filter(pk=mapping.pk).update(status='canceled')
Allocation.objects.filter(pk=allocation.pk).update(status='canceled')
expect(first, 200, 50, 15)
Line.objects.filter(pk=other_line.pk).update(status='canceled')
expect(first, 100, 30, 5)
Bill.objects.filter(pk=bill.pk).update(confirm_status='canceled')
expect(first, 0, 0, 0)
expect(second, 0, 0, 0)
Bill.objects.filter(pk=bill.pk).update(confirm_status='confirmed')
Line.objects.filter(pk=line.pk).update(net_amount=110)
expect(first, 110, 30, 5)
ContractLine.objects.filter(pk=first_contract_line.pk).update(project=second)
expect(first, 0, 0, 0)
expect(second, 510, 110, 65)
assert list(service.annotate_project_totals(Project.objects.all()).filter(_accumulated_receivable=510)) == [second]

# Run the production filter initializer and amount filters with Django's filter engine.
filter_tree = ast.parse((ROOT / 'netbox_contract/filtersets.py').read_text(encoding='utf-8-sig'))
filter_class = next(
    node for node in filter_tree.body
    if isinstance(node, ast.ClassDef) and node.name == 'RevenueProjectFilterSet'
)
filter_body = [
    node for node in filter_class.body
    if (isinstance(node, ast.FunctionDef) and node.name in ('__init__', 'filter_total'))
    or (isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Name) and target.id in service.PROJECT_TOTAL_LABELS for target in node.targets
    ))
]
filter_body.append(ast.parse('class Meta:\n    model = RevenueProject\n    fields = ()').body[0])
filter_class.body = filter_body
filter_namespace = {
    '__name__': 'netbox_contract.filtersets', '__package__': 'netbox_contract',
    'NetBoxModelFilterSet': django_filters.FilterSet, 'django_filters': django_filters, 'RevenueProject': Project,
    '_': lambda value: value,
}
exec(compile(ast.fix_missing_locations(ast.Module(body=[filter_class], type_ignores=[])),
             '<project-filters>', 'exec'), filter_namespace)
ProjectFilter = filter_namespace['RevenueProjectFilterSet']
for field, value in zip(service.PROJECT_TOTAL_LABELS, (510, 110, 65)):
    filters = ProjectFilter(data={field: value}, queryset=Project.objects.all())
    assert filters.is_valid(), filters.errors
    assert list(filters.qs) == [second]
    assert ProjectFilter.base_filters[field].method == 'filter_total'
assert list(ProjectFilter(data={'accumulated_receivable': '0'}, queryset=Project.objects.all()).qs) == [first]

# Verify the actual API declaration exposes all three values and discards attempted writes.
serializers = importlib.import_module('rest_framework.serializers')

serializer_tree = ast.parse((ROOT / 'netbox_contract/api/serializers.py').read_text(encoding='utf-8-sig'))
serializer_class = next(
    node for node in serializer_tree.body
    if isinstance(node, ast.ClassDef) and node.name == 'RevenueProjectSerializer'
)
serializer_base = type('ProjectSerializerBase', (serializers.ModelSerializer,), {
    'Meta': type('Meta', (), {'model': Project, 'fields': '__all__'}),
})
serializer_namespace = {'serializers': serializers, '_RevenueProjectSerializerBase': serializer_base}
exec(compile(ast.Module(body=[serializer_class], type_ignores=[]), '<project-api>', 'exec'), serializer_namespace)
ProjectSerializer = serializer_namespace['RevenueProjectSerializer']
serialized = ProjectSerializer(service.annotate_project_totals(Project.objects.filter(pk=second.pk)).get()).data
assert tuple(Decimal(serialized[name]) for name in service.PROJECT_TOTAL_LABELS) == (
    Decimal('510'), Decimal('110'), Decimal('65'),
)
attempted_write = ProjectSerializer(data={'name': 'injected', **dict.fromkeys(service.PROJECT_TOTAL_LABELS, '999')})
assert attempted_write.is_valid(), attempted_write.errors
assert not set(service.PROJECT_TOTAL_LABELS).intersection(attempted_write.validated_data)

# Apply the schema migration to an empty project table.
state_module = importlib.import_module('django.db.migrations.state')
state = state_module.ProjectState()
state.add_model(state_module.ModelState(
    'netbox_contract', 'RevenueProject', [
        ('id', models.AutoField(primary_key=True)), ('name', models.CharField(max_length=100)),
        *[(name, models.DecimalField(max_digits=14, decimal_places=2, default=0))
          for name in service.PROJECT_TOTAL_LABELS],
    ], options={'db_table': 'empty_project_totals'},
))
initial_model = state.apps.get_model('netbox_contract', 'RevenueProject')
with connection.schema_editor() as editor:
    editor.create_model(initial_model)
migration_spec = importlib.util.spec_from_file_location(
    'project_totals_migration', ROOT / 'netbox_contract/migrations/0059_project_totals_are_calculated.py',
)
migration_module = importlib.util.module_from_spec(migration_spec)
migration_spec.loader.exec_module(migration_module)
for operation in migration_module.Migration.operations:
    next_state = state.clone()
    operation.state_forwards('netbox_contract', next_state)
    with connection.schema_editor() as editor:
        operation.database_forwards('netbox_contract', editor, state, next_state)
    state = next_state
upgraded = state.apps.get_model('netbox_contract', 'RevenueProject')
assert not upgraded.objects.exists()
assert not set(service.PROJECT_TOTAL_LABELS).intersection(field.name for field in upgraded._meta.fields)
print('Project totals: empty, read-only, split projects, duplicate amounts, cancellations, '
      'adjustments, reassignment, production amount filters, read-only API and schema migration passed.')
