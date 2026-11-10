from django.db import migrations, models
import netbox_contract.framework_pricing


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0070_revenuesettlementoperation')]
    operations = [
        migrations.AddField(
            model_name='contracttype',
            name='maintenance_pricing_mode',
            field=models.CharField(
                max_length=16,
                default='auto',
                verbose_name='维护收费界面',
                choices=[('auto', '按分类名称识别'), ('framework', '框架代维'), ('disabled', '不启用')],
            ),
        ),
        migrations.AddField(
            model_name='contract',
            name='maintenance_pricing',
            field=models.JSONField(
                default=dict,
                blank=True,
                verbose_name='维护收费标准',
                validators=[netbox_contract.framework_pricing.validate_framework_pricing],
            ),
        ),
    ]
