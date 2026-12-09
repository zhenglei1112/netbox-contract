from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('netbox_contract', '0072_remove_maintenance_pricing_status')]
    operations = [
        migrations.AddField('revenuereceivableline', 'review_history',
                            models.JSONField(default=list, editable=False)),
        migrations.AddField('revenuereceivableline', 'generation_paused',
                            models.BooleanField(default=False, editable=False)),
    ]
