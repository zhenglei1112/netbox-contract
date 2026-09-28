from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_contract', '0056_rule_driven_receivable_triggers'),
    ]

    operations = [
        migrations.AddField(
            model_name='revenuereceivablebill',
            name='coordination_status',
            field=models.CharField(
                default='pending',
                max_length=50,
            ),
        ),
        migrations.AddField(
            model_name='revenuereceivablebill',
            name='expected_pay_date',
            field=models.DateField(
                blank=True,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='revenuereceivablebill',
            name='coordination_notes',
            field=models.CharField(
                blank=True,
                default='',
                max_length=255,
            ),
        ),
    ]
