from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0060_simplify_revenue_project_status')]

    operations = [
        migrations.AddField(
            model_name='revenuebillingrule',
            name='billing_cycle_mode',
            field=models.CharField(
                max_length=50, default='calendar', verbose_name='周期模式',
                choices=[('calendar', '自然周期'), ('anniversary', '服务起始日滚动（对日）')],
            ),
        ),
    ]
