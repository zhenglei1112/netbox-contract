from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0068_revenueorder_attachment')]

    operations = [
        migrations.AddField(
            model_name='revenuecontractversion', name='attachment_name',
            field=models.CharField(max_length=255, blank=True, default='', verbose_name='附件名称'),
        ),
        migrations.AddField(
            model_name='revenueorder', name='attachment_name',
            field=models.CharField(max_length=255, blank=True, default='', verbose_name='附件名称'),
        ),
    ]
