from django.core.validators import MinValueValidator
from django.db import migrations, models


def preserve_receivable_net_amounts(apps, schema_editor):
    """Translate historical deductions without changing receivable balances."""
    receivables = [
        apps.get_model('netbox_contract', name).objects.using(schema_editor.connection.alias)
        for name in ('RevenueReceivableBill', 'RevenueReceivableLine')
    ]
    # Validate both tables before updating either or removing historical fields.
    for rows in receivables:
        invalid_ids = list(rows.filter(
            models.Q(amount__lt=0) | models.Q(net_amount__lt=0)
            | models.Q(net_amount__gt=models.F('amount'))
        ).order_by('pk').values_list('pk', flat=True)[:20])
        if invalid_ids:
            raise RuntimeError(
                f'0066: {rows.model._meta.label} has balances that cannot be represented '
                f'as SLA deductions (0 <= net_amount <= amount); IDs (first 20): {invalid_ids}. '
                'Review these balances before retrying the migration.'
            )
    for rows in receivables:
        rows.update(sla_deduction=models.F('amount') - models.F('net_amount'))


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0065_remove_revenue_trigger_records')]

    operations = [
        migrations.AddField('revenuereceivablebill', 'sla_deduction', models.DecimalField(
            max_digits=14, decimal_places=2, default=0, editable=False, verbose_name='SLA扣款',
        )),
        migrations.AddField('revenuereceivableline', 'sla_deduction', models.DecimalField(
            max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)],
            verbose_name='SLA扣款', help_text='填写非负扣款金额，应收净额自动计算。',
        )),
        migrations.RunPython(preserve_receivable_net_amounts, migrations.RunPython.noop),
        migrations.DeleteModel('RevenueAdjustmentRecord'),
        migrations.RemoveField('revenuereceivablebill', 'adjusted_amount'),
        migrations.RemoveField('revenuereceivableline', 'adjusted_amount'),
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
