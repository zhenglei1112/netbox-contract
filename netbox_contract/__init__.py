from netbox.plugins import PluginConfig


class ContractsConfig(PluginConfig):
    name = 'netbox_contract'
    verbose_name = 'Netbox contract'
    description = 'Contract management plugin for Netbox'
    version = '2.4.2'
    author = 'Marc Lebreuil'
    author_email = 'marc@famillelebreuil.net'
    base_url = 'contracts'
    min_version = '4.3.0'
    required_settings = []
    default_settings = {
        'top_level_menu': False,
        'mandatory_contract_fields': [],
        'hidden_contract_fields': [],
        'mandatory_invoice_fields': [],
        'hidden_invoice_fields': [],
        'mandatory_dimensions': [],
    }

    def ready(self):
        super().ready()
        from . import jobs  # noqa: F401 - register the hourly NetBox system job
        from django.db.models.signals import pre_delete
        from .services.revenue_pricing_state import protect_deletion
        pre_delete.connect(protect_deletion, dispatch_uid='netbox_contract.pricing_delete_guard')


config = ContractsConfig
