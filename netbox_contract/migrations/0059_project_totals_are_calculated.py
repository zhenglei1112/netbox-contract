from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('netbox_contract', '0058_remove_revenue_receivable_plan_and_upgrade_billing_rules'),
    ]

    operations = [
        migrations.RemoveField(model_name='revenueproject', name='accumulated_receivable'),
        migrations.RemoveField(model_name='revenueproject', name='accumulated_invoice'),
        migrations.RemoveField(model_name='revenueproject', name='accumulated_receipt'),
    ]
