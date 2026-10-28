from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0064_remove_contract_line_order_id')]

    operations = [
        migrations.RemoveField('revenuereceivableline', 'trigger_record'),
        migrations.DeleteModel('RevenueTriggerRecord'),
        migrations.RemoveField('revenuebillingrule', 'trigger_event'),
        migrations.RemoveField('revenuebillingrule', 'trigger_offset_days'),
        migrations.RemoveField('revenuebillingrule', 'custom_trigger_name'),
        migrations.RemoveField('revenuebillingrule', 'stage_amount_mode'),
        migrations.AlterField('revenuebillingrule', 'amount_method', models.CharField(
            max_length=30, default='recurring', verbose_name='金额算法',
            choices=[('recurring', '周期单价数量'), ('fixed', '固定金额'), ('percentage', '本次比例')],
        )),
    ]
