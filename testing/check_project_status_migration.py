"""Apply migration 0060 to a empty SQLite project table."""

import importlib.util
from pathlib import Path
import sys

import django
from django.conf import settings

settings.configure(
    INSTALLED_APPS=[],
    DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
)
django.setup()


def run(scenario):
    from django.db import connection, models
    from django.db.migrations.state import ModelState, ProjectState

    path = (Path(__file__).resolve().parents[1] / 'netbox_contract' / 'migrations'
            / '0060_simplify_revenue_project_status.py')
    spec = importlib.util.spec_from_file_location('migration_0060', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    state = ProjectState()
    state.add_model(ModelState('netbox_contract', 'RevenueProject', [
        ('id', models.AutoField(primary_key=True)),
        ('status', models.CharField(max_length=50)),
    ]))
    Project = state.apps.get_model('netbox_contract', 'RevenueProject')
    with connection.schema_editor() as editor:
        editor.create_model(Project)

    migration = module.Migration('0060', 'netbox_contract')
    with connection.schema_editor() as editor:
        final = migration.apply(state, editor)
    MigratedProject = final.apps.get_model('netbox_contract', 'RevenueProject')
    assert list(MigratedProject._meta.get_field('status').choices) == [
        ('pending', '待启动'), ('in_progress', '进行中'), ('suspended', '暂停'),
        ('completed', '已完成'), ('terminated', '已终止'),
    ]
    connection.check_constraints()
    print(f'{scenario}: project status schema verified')


if __name__ == '__main__':
    run(sys.argv[1])
