from django.db import migrations


def remove_item_status(apps, schema_editor):
    contracts = apps.get_model('netbox_contract', 'Contract').objects.using(schema_editor.connection.alias)
    for contract in contracts.only('pk', 'maintenance_pricing').iterator(chunk_size=500):
        value = contract.maintenance_pricing
        if not isinstance(value, dict):
            continue
        changed = False
        for group in ('services', 'materials'):
            items = value.get(group)
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict) and 'status' in item:
                    del item['status']
                    changed = True
        if changed:
            contracts.filter(pk=contract.pk).update(maintenance_pricing=value)


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0071_contract_maintenance_pricing')]
    operations = [migrations.RunPython(remove_item_status, migrations.RunPython.noop)]
