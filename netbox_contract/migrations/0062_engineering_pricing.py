from django.db import migrations, models


PRICING = [('fixed', '固定总价'), ('unit', '单价数量')]
METHODS = [
    ('recurring', '周期单价数量'),
    ('fixed', '固定金额'),
    ('percentage', '本次比例'),
    ('per_event', '按次确认金额'),
    ('cumulative_amount', '累计目标金额'),
    ('cumulative_percentage', '累计目标比例'),
]


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0061_revenue_billing_cycle_mode')]

    operations = [
        migrations.AddField(
            'revenuecontractline',
            'pricing_mode',
            models.CharField(max_length=20, choices=PRICING, default='unit', verbose_name='计价方式'),
        ),
        migrations.AddField(
            'revenuecontractline',
            'agreed_amount',
            models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True, verbose_name='合同项金额'),
        ),
        migrations.AlterField(
            'revenuecontractline',
            'unit_price',
            models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True, verbose_name='单价'),
        ),
        migrations.AlterField(
            'revenuecontractline',
            'quantity',
            models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True, verbose_name='数量'),
        ),
        migrations.AlterField(
            'revenuecontractline', 'unit', models.CharField(max_length=50, blank=True, verbose_name='单位')
        ),
        migrations.AlterField(
            'revenuecontractline', 'charge_item', models.CharField(max_length=200, verbose_name='合同项名称')
        ),
        migrations.AddField(
            'revenuebillingrule',
            'amount_method',
            models.CharField(max_length=30, choices=METHODS, default='recurring', verbose_name='金额算法'),
        ),
        migrations.AddField(
            'revenuebillingrule',
            'custom_trigger_name',
            models.CharField(max_length=100, blank=True, verbose_name='自定义节点名称'),
        ),
        migrations.AddField(
            'revenuetriggerrecord', 'stage_sequence', models.PositiveIntegerField(default=1, verbose_name='阶段顺序')
        ),
        migrations.AddField(
            'revenuetriggerrecord',
            'calculation_snapshot',
            models.JSONField(default=dict, blank=True, editable=False, verbose_name='确认计算快照'),
        ),
        migrations.AlterField(
            'revenuebillingrule',
            'trigger_event',
            models.CharField(
                max_length=50,
                blank=True,
                verbose_name='触发节点',
                choices=[
                    ('commencement', '开工'),
                    ('progress', '进度确认'),
                    ('initial_acceptance', '初验'),
                    ('final_acceptance', '终验'),
                    ('warranty_expiry', '质保期届满'),
                    ('custom', '自定义节点'),
                    ('activation', '开通'),
                    ('acceptance', '验收'),
                    ('delivery', '交付'),
                ],
            ),
        ),
        migrations.AlterField(
            'revenuetriggerrecord',
            'trigger_event',
            models.CharField(
                max_length=50,
                verbose_name='触发节点',
                choices=[
                    ('commencement', '开工'),
                    ('progress', '进度确认'),
                    ('initial_acceptance', '初验'),
                    ('final_acceptance', '终验'),
                    ('warranty_expiry', '质保期届满'),
                    ('custom', '自定义节点'),
                    ('activation', '开通'),
                    ('acceptance', '验收'),
                    ('delivery', '交付'),
                ],
            ),
        ),
        migrations.AddConstraint(
            'revenuecontractline',
            models.CheckConstraint(
                condition=(
                    models.Q(
                        pricing_mode='fixed',
                        agreed_amount__gt=0,
                        agreed_amount__isnull=False,
                        unit_price__isnull=True,
                        quantity__isnull=True,
                        unit='',
                    )
                )
                | (
                    models.Q(
                        pricing_mode='unit',
                        agreed_amount__isnull=True,
                        unit_price__gte=0,
                        unit_price__isnull=False,
                        quantity__gt=0,
                        quantity__isnull=False,
                    )
                    & ~models.Q(unit='')
                ),
                name='revenue_line_valid_pricing',
            ),
        ),
        migrations.AddConstraint(
            'revenuetriggerrecord',
            models.CheckConstraint(condition=models.Q(stage_sequence__gte=1), name='revenue_event_positive_sequence'),
        ),
    ]
