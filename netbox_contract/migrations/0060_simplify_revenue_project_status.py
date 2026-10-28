from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('netbox_contract', '0059_project_totals_are_calculated'),
    ]

    operations = [
        migrations.AlterField(
            model_name='revenueproject',
            name='status',
            field=models.CharField(
                choices=[
                    ('pending', '待启动'),
                    ('in_progress', '进行中'),
                    ('suspended', '暂停'),
                    ('completed', '已完成'),
                    ('terminated', '已终止'),
                ],
                max_length=50,
                verbose_name='状态',
            ),
        ),
    ]
