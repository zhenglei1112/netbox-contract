from django.core.validators import MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0065_remove_revenue_trigger_records')]

    operations = [
        migrations.DeleteModel('RevenueAdjustmentRecord'),
        migrations.RemoveField('revenuereceivablebill', 'adjusted_amount'),
        migrations.RemoveField('revenuereceivableline', 'adjusted_amount'),
        migrations.AddField('revenuereceivablebill', 'sla_deduction', models.DecimalField(
            max_digits=14, decimal_places=2, default=0, editable=False, verbose_name='SLA扣款',
        )),
        migrations.AddField('revenuereceivableline', 'sla_deduction', models.DecimalField(
            max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)],
            verbose_name='SLA扣款', help_text='填写非负扣款金额，应收净额自动计算。',
        )),
        migrations.AlterField('revenuereceivablebill', 'net_amount', models.DecimalField(
            max_digits=14, decimal_places=2, default=0, editable=False, verbose_name='应收净额',
        )),
        migrations.AlterField('revenuereceivableline', 'net_amount', models.DecimalField(
            max_digits=14, decimal_places=2, default=0, editable=False, verbose_name='应收净额',
        )),
        migrations.AddConstraint('revenuereceivablebill', models.CheckConstraint(
            condition=models.Q(sla_deduction__gte=0, sla_deduction__lte=models.F('amount'))
            & models.Q(net_amount=models.F('amount') - models.F('sla_deduction')),
            name='revenue_bill_valid_sla_amounts',
        )),
        migrations.AddConstraint('revenuereceivableline', models.CheckConstraint(
            condition=models.Q(sla_deduction__gte=0, sla_deduction__lte=models.F('amount'))
            & models.Q(net_amount=models.F('amount') - models.F('sla_deduction')),
            name='revenue_line_valid_sla_amounts',
        )),
    ]
