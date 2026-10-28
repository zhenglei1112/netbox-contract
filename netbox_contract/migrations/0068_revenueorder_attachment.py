from django.db import migrations, models

import netbox_contract.validators


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0067_revenuecontractversion_attachment')]

    operations = [
        migrations.AddField(
            model_name='revenueorder', name='attachment',
            field=models.FileField(
                blank=True, max_length=255,
                upload_to='netbox_contract/revenue_orders/%Y/%m/',
                validators=[netbox_contract.validators.validate_pdf_attachment],
                verbose_name='PDF附件',
            ),
        ),
    ]
