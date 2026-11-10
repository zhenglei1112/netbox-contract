"""Optional OA integration for filtering a contract's orders by payment number."""

from importlib import import_module

from django.apps import apps
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.views import View

from .models import Contract, Invoice
from .services.payment_orders import matching_payment_orders, payment_order_validation


class ContractPaymentOrdersView(PermissionRequiredMixin, View):
    permission_required = ('netbox_contract.view_contract', 'netbox_oa.view_maintenanceorder')

    def get(self, request, pk):
        if not apps.is_installed('netbox_oa'):
            raise Http404
        contract = get_object_or_404(Contract.objects.restrict(request.user, 'view'), pk=pk)
        app_name = apps.get_app_config('netbox_oa').name
        oa_views = import_module(f'{app_name}.contract_views')
        oa_tables = import_module(f'{app_name}.contract_tables')
        orders = oa_views.contract_orders(request.user, contract.pk)
        payment = None
        if request.GET.get('payment'):
            if not request.user.has_perm('netbox_contract.view_invoice'):
                raise PermissionDenied
            try:
                payment_id = int(request.GET['payment'])
            except (TypeError, ValueError):
                raise Http404
            payment = get_object_or_404(
                Invoice.objects.restrict(request.user, 'view').filter(
                    contracts=contract,
                ).exclude(template=True), pk=payment_id,
            )
            orders = matching_payment_orders(orders, payment.number)
        table = oa_tables.contract_order_table(request, orders)
        return render(request, 'netbox_contract/inc/payment_orders.html', {
            'oa_table': table,
            'payment': payment,
            # Table data includes the permission-scoped acceptance annotations
            # for every matching order, independently of the current page.
            'payment_validation': payment_order_validation(payment, table.data) if payment else None,
        })
