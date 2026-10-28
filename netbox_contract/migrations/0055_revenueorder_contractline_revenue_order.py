import django.db.models.deletion
import netbox.models.deletion
import taggit.managers
import utilities.json
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_contract', '0054_revenuereceivableline_receivable_plan'),
    ]

    operations = [
        migrations.CreateModel(
            name='RevenueOrder',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ('created', models.DateTimeField(auto_now_add=True, null=True)),
                ('last_updated', models.DateTimeField(auto_now=True, null=True)),
                ('custom_field_data', models.JSONField(blank=True, default=dict, encoder=utilities.json.CustomFieldJSONEncoder)),
                ('order_code', models.CharField(max_length=100)),
                ('name', models.CharField(blank=True, max_length=200)),
                ('amount', models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ('start_date', models.DateField(blank=True, null=True)),
                ('end_date', models.DateField(blank=True, null=True)),
                ('status', models.CharField(default='draft', max_length=50)),
                ('source_system', models.CharField(default='REVENUE_SYS', max_length=50)),
                ('external_id', models.CharField(blank=True, max_length=100)),
                ('contract', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='orders', to='netbox_contract.revenuecontract')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='revenue_orders', to='netbox_contract.revenueproject')),
                ('tags', taggit.managers.TaggableManager(through='extras.TaggedItem', to='extras.Tag')),
            ],
            options={
                'verbose_name': '收入订单/开工单',
                'verbose_name_plural': '收入订单/开工单',
                'ordering': ('contract', 'project', 'order_code'),
                'constraints': [models.UniqueConstraint(fields=('contract', 'project', 'order_code'), name='unique_revenue_order_contract_project_code')],
            },
            bases=(netbox.models.deletion.DeleteMixin, models.Model),
        ),
        migrations.AddField(
            model_name='revenuecontractline',
            name='revenue_order',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='contract_lines', to='netbox_contract.revenueorder'),
        ),
    ]
