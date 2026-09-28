import django.db.models.deletion
from django.db import migrations, models


def backfill_legacy_targets(apps, schema_editor):
    """Resolve real targets before dropping legacy links or adding constraints."""
    alias = schema_editor.connection.alias
    Trigger = apps.get_model('netbox_contract', 'RevenueTriggerRecord')
    Adjustment = apps.get_model('netbox_contract', 'RevenueAdjustmentRecord')
    Line = apps.get_model('netbox_contract', 'RevenueReceivableLine')
    Rule = apps.get_model('netbox_contract', 'RevenueBillingRule')
    rule_lines = dict(Rule.objects.using(alias).values_list('pk', 'contract_line_id'))
    for record in Trigger.objects.using(alias).select_related('plan').order_by('pk').iterator():
        rule_id = record.billing_rule_id or (record.plan.billing_rule_id if record.plan_id else None)
        line_id = rule_lines.get(rule_id)
        if not line_id:
            raise RuntimeError(f'0058: trigger {record.pk} has no resolvable billing rule/contract line; repair its legacy association first.')
        if record.plan_id and (record.plan.billing_rule_id != rule_id or record.plan.contract_line_id != line_id):
            raise RuntimeError(f'0058: trigger {record.pk} has conflicting plan and billing rule associations.')
        Trigger.objects.using(alias).filter(pk=record.pk).update(
            billing_rule_id=rule_id, contract_line_id=line_id,
            event_code=f'legacy-trigger-{record.pk}',
        )
    for record in Adjustment.objects.using(alias).filter(receivable_line__isnull=True).order_by('pk').iterator():
        candidates = list(Line.objects.using(alias).filter(receivable_plan_id=record.plan_id).values_list('pk', flat=True)[:2]) if record.plan_id else []
        if len(candidates) != 1:
            raise RuntimeError(f'0058: adjustment {record.pk} cannot be uniquely linked to a receivable line (plan {record.plan_id}); resolve the association before retrying. No records were deleted.')
        Adjustment.objects.using(alias).filter(pk=record.pk).update(receivable_line_id=candidates[0])
    # PostgreSQL must finish deferred FK checks before subsequent ALTER TABLEs.
    if schema_editor.connection.vendor == 'postgresql':
        with schema_editor.connection.cursor() as cursor:
            cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')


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
        migrations.RunPython(backfill_legacy_targets),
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
