from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_contract', '0073_receivable_review'),
    ]

    operations = [
        migrations.AlterField(
            model_name='revenuereceivableline',
            name='risk_status',
            field=models.CharField(default='normal', max_length=50),
        ),
    ]
