from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0069_revenue_attachment_names')]

    operations = [
        migrations.CreateModel(
            name='RevenueSettlementOperation',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('key', models.CharField(max_length=64, unique=True)),
                ('result', models.JSONField(default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('contract', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                               related_name='+', to='netbox_contract.revenuecontract')),
            ],
            options={'default_permissions': ()},
        ),
    ]
