from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0063_revenue_billing_rule_receivable_date')]

    operations = [
        migrations.RemoveField('revenuecontractline', 'order_id'),
        migrations.AlterField('revenuereceivableline', 'receivable_date', models.DateField(verbose_name='应收日期')),
        migrations.AlterField('revenuereceivableline', 'due_date', models.DateField(verbose_name='到期日期')),
    ]
