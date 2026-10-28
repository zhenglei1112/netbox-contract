from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0062_engineering_pricing')]

    operations = [
        migrations.AddField(
            model_name='revenuebillingrule',
            name='receivable_date',
            field=models.DateField(blank=True, null=True, verbose_name='应收日期'),
        ),
    ]
