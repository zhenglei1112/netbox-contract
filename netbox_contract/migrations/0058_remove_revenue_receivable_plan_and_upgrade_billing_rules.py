import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_contract', '0057_revenuereceivablebill_coordination_status'),
    ]

    operations = [
        # 5. 增强 RevenueBillingRule
        migrations.AddField(
            model_name='revenuebillingrule',
            name='stage_amount_mode',
            field=models.CharField(
                blank=True,
                default='full',
                max_length=50,
            ),
        ),
        migrations.AddField(
            model_name='revenuebillingrule',
            name='fixed_amount',
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=14,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='revenuebillingrule',
            name='milestone_percentage',
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=5,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='revenuebillingrule',
            name='total_cap_amount',
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=14,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='revenuebillingrule',
            name='unit_price',
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=14,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='revenuebillingrule',
            name='quantity',
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=14,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='revenuebillingrule',
            name='valid_from',
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='revenuebillingrule',
            name='valid_to',
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='revenuebillingrule',
            name='billing_month_offset',
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='revenuebillingrule',
            name='is_month_end',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='revenuebillingrule',
            name='payment_term_days',
            field=models.PositiveIntegerField(default=30),
        ),

        # 6. 增强 RevenueBillingSegment
        migrations.AddField(
            model_name='revenuebillingsegment',
            name='receivable_line',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='segments',
                to='netbox_contract.revenuereceivableline',
            ),
        ),

        # 7. 增强 RevenueTriggerRecord
        migrations.AddField(
            model_name='revenuetriggerrecord',
            name='contract_line',
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='trigger_records',
                to='netbox_contract.revenuecontractline',
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='revenuetriggerrecord',
            name='event_code',
            field=models.CharField(default='', max_length=100),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='revenuetriggerrecord',
            name='expected_trigger_date',
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name='revenuetriggerrecord',
            name='actual_trigger_date',
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='revenuetriggerrecord',
            name='event_amount',
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=14,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='revenuetriggerrecord',
            name='event_percentage',
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=5,
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name='revenuetriggerrecord',
            name='status',
            field=models.CharField(default='pending', max_length=50),
        ),
        migrations.AlterField(
            model_name='revenuetriggerrecord',
            name='contract_line',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name='trigger_records',
                to='netbox_contract.revenuecontractline',
            ),
        ),
        migrations.AlterField(
            model_name='revenuetriggerrecord',
            name='billing_rule',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name='trigger_records',
                to='netbox_contract.revenuebillingrule',
            ),
        ),
        migrations.AddConstraint(
            model_name='revenuetriggerrecord',
            constraint=models.UniqueConstraint(
                fields=('billing_rule', 'event_code'),
                name='unique_rule_event_code',
            ),
        ),

        # 8. 增强 RevenueReceivableLine
        migrations.AddField(
            model_name='revenuereceivableline',
            name='status',
            field=models.CharField(default='active', max_length=50),
        ),
        migrations.AddField(
            model_name='revenuereceivableline',
            name='canonical_period',
            field=models.CharField(blank=True, default='', max_length=50),
        ),
        migrations.AddField(
            model_name='revenuereceivableline',
            name='trigger_record',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='receivable_lines',
                to='netbox_contract.revenuetriggerrecord',
            ),
        ),
        migrations.AddField(
            model_name='revenuereceivableline',
            name='calculation_snapshot',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AlterField(
            model_name='revenuereceivableline',
            name='idempotent_key',
            field=models.CharField(max_length=255),
        ),
        migrations.AddConstraint(
            model_name='revenuereceivableline',
            constraint=models.UniqueConstraint(
                condition=models.Q(status='active'),
                fields=('idempotent_key',),
                name='unique_active_receivable_line_idempotent_key',
            ),
        ),
        # 1. 移除旧约束
        migrations.RemoveConstraint(
            model_name='revenuetriggerrecord',
            name='revenue_trigger_requires_target',
        ),
        migrations.RemoveConstraint(
            model_name='revenueadjustmentrecord',
            name='revenue_adjustment_has_target',
        ),

        # 2. 移除旧外键关联
        migrations.RemoveField(
            model_name='revenuetriggerrecord',
            name='plan_version',
        ),
        migrations.RemoveField(
            model_name='revenuetriggerrecord',
            name='plan',
        ),
        migrations.RemoveField(
            model_name='revenueadjustmentrecord',
            name='plan',
        ),
        migrations.RemoveField(
            model_name='revenuereceivableline',
            name='receivable_plan',
        ),

        # 3. 删除旧模型
        migrations.DeleteModel(
            name='RevenueReceivablePlanVersion',
        ),
        migrations.DeleteModel(
            name='RevenueReceivablePlan',
        ),

        # 4. 调整 RevenueAdjustmentRecord 目标字段
        migrations.AlterField(
            model_name='revenueadjustmentrecord',
            name='receivable_line',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='adjustment_records',
                to='netbox_contract.revenuereceivableline',
            ),
        ),

        migrations.AlterModelOptions(
            name='revenuetriggerrecord',
            options={'ordering': ('billing_rule', '-created')},
        ),
    ]
