from django.db import migrations, models

import netbox_contract.validators


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0066_sla_deduction_remove_adjustments')]

    operations = [
        migrations.AddField(
            model_name='revenuecontractversion', name='attachment',
            field=models.FileField(
                blank=True, max_length=255,
                upload_to='netbox_contract/revenue_versions/%Y/%m/',
                validators=[netbox_contract.validators.validate_pdf_attachment],
                verbose_name='PDF附件',
                help_text='上传此合同版本的 PDF 文件，可在合同详情页预览。',
            ),
        ),
    ]
