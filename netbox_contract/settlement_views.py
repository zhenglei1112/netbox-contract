"""Contract-context settlement screens, including registration-only recovery."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.http import JsonResponse
from django import forms as django_forms
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from . import models as m
from .settlement_forms import (
    InvoiceDetails, InvoiceDocumentForm, ReceiptDocumentForm, SettlementHeaderForm,
    SettlementRows, visible,
)
from .services.revenue_settlement import remaining, settle, total


class RevenueContractSettlementView(View):
    template_name = 'netbox_contract/revenue_settlement.html'

    def get(self, request, pk, kind):
        return self.respond(request, pk, kind)

    def post(self, request, pk, kind):
        return self.respond(request, pk, kind)

    def respond(self, request, pk, kind):
        if kind not in ('invoice', 'receipt'):
            raise PermissionDenied
        contract = get_object_or_404(visible(m.RevenueContract, request.user), pk=pk)
        mode = request.GET.get('mode', 'existing')
        if mode not in ('existing', 'new'):
            raise PermissionDenied
        relation = 'revenueinvoicemapping' if kind == 'invoice' else 'revenuereceiptallocation'
        permissions = [f'netbox_contract.add_{relation}']
        if mode == 'new':
            permissions += (
                ['netbox_contract.add_revenueinvoice', 'netbox_contract.add_revenueinvoiceline']
                if kind == 'invoice' else ['netbox_contract.add_revenuereceipt'])
        if not request.user.has_perms(permissions):
            raise PermissionDenied

        base_return = contract.get_absolute_url()
        candidate = request.GET.get('return_url', base_return + '#contract-chain')
        parts = urlsplit(candidate)
        return_url = (
            candidate if not parts.scheme and not parts.netloc and parts.path == base_return
            else base_return + '#contract-chain')
        payload = dict(contract=pk, user=request.user.pk, kind=kind, mode=mode)
        error = ''
        if request.method == 'POST':
            token = request.POST.get('operation_token', '')
            try:
                operation = signing.loads(token, salt='revenue-settlement', max_age=7200)
                if any(operation.get(key) != value for key, value in payload.items()):
                    raise signing.BadSignature
                operation_key = operation['key']
            except (signing.BadSignature, KeyError, TypeError):
                messages.error(request, '操作页面已过期，请重新打开后提交。')
                return redirect(request.get_full_path())
            previous = m.RevenueSettlementOperation.objects.filter(key=operation_key, contract=contract).first()
            if previous:
                messages.info(request, '该操作已完成，未重复登记或分配。')
                return self.finish(request, contract, kind, previous.result, return_url)
        else:
            operation_key = uuid4().hex
            token = signing.dumps(dict(payload, key=operation_key), salt='revenue-settlement')

        data = request.POST if request.method == 'POST' else None
        header = SettlementHeaderForm(data, prefix='settlement', contract=contract, user=request.user,
                                      kind=kind, mode=mode,
                                      initial={'source': request.GET.get('source'),
                                               'operator': request.user.get_username(),
                                               'approval_batch_no': 'SET-' + operation_key[:20]})
        source = None
        if mode == 'existing':
            source_id = request.POST.get('settlement-source') if data is not None else request.GET.get('source')
            if source_id and str(source_id).isdigit():
                source = header.fields['source'].queryset.filter(pk=source_id).first()

        targets = visible(m.RevenueReceivableLine, request.user).filter(
            bill__contract=contract, contract_line__contract=contract, status='active',
            bill__confirm_status='confirmed', bill__in=visible(m.RevenueReceivableBill, request.user),
        ).select_related(
            'bill', 'contract_line__project', 'contract_line__revenue_order', 'billing_rule').order_by('pk')
        scoped = targets
        if request.GET.get('line'):
            scoped = scoped.filter(pk=request.GET['line']) if request.GET['line'].isdigit() else targets.none()
        elif request.GET.get('bill'):
            scoped = scoped.filter(bill_id=request.GET['bill']) if request.GET['bill'].isdigit() else targets.none()
        selected = list(scoped) if request.GET.get('line') or request.GET.get('bill') else []
        if request.GET.get('line') or request.GET.get('bill'):
            targets = scoped
        initial_rows = []
        source_details = (
            list(visible(m.RevenueInvoiceLine, request.user).filter(invoice=source))
            if kind == 'invoice' and source else [])
        for detail in source_details:
            detail.settlement_available = detail.amount - total(detail.receivable_mappings, 'mapped_amount')
        if request.method == 'GET' and request.GET.get('format') == 'source':
            if not source:
                return JsonResponse({'error': '请选择有查看权限的当前客户记录。'}, status=400)
            used = (total(m.RevenueInvoiceMapping.objects.filter(invoice_line__invoice=source), 'mapped_amount')
                    if kind == 'invoice' else total(source.allocations, 'allocated_amount'))
            return JsonResponse({
                'id': source.pk, 'label': str(source), 'url': source.get_absolute_url(),
                'amount': f'{source.amount:.2f}', 'available': f'{source.amount - used:.2f}',
                'details': [{'id': detail.pk, 'name': detail.item_name, 'number': detail.line_no,
                             'amount': f'{detail.amount:.2f}', 'available': f'{detail.settlement_available:.2f}'}
                            for detail in source_details],
            })
        for line in selected:
            line.settlement_mapped = total(line.invoice_mappings, 'mapped_amount')
            line.settlement_received = total(line.receipt_allocations, 'allocated_amount')
            line.settlement_remaining = remaining(line, kind)
            balance = remaining(line, kind)
            if balance <= 0:
                continue
            initial = {'receivable_line': line.pk}
            if len(selected) == 1 and balance > 0:
                if mode == 'new':
                    initial['amount'] = balance
                elif kind == 'invoice' and len(source_details) == 1:
                    detail = source_details[0]
                    available = detail.amount - total(detail.receivable_mappings, 'mapped_amount')
                    initial.update(invoice_line=detail.pk, amount=min(balance, available))
                elif kind == 'receipt' and source:
                    initial['amount'] = min(balance, source.amount - total(source.allocations, 'allocated_amount'))
            initial_rows.append(initial)
        row_kwargs = dict(targets=targets, user=request.user, kind=kind, mode=mode, source=source)
        rows = SettlementRows(data, prefix='rows', initial=initial_rows or [{}], form_kwargs=row_kwargs)
        document_form = details = None
        if mode == 'new':
            cls = InvoiceDocumentForm if kind == 'invoice' else ReceiptDocumentForm
            instance = m.RevenueInvoice(customer=contract.customer) if kind == 'invoice' else m.RevenueReceipt(
                customer=contract.customer, status='unmatched')
            initial_amount = remaining(selected[0], kind) if len(selected) == 1 else None
            document_form = cls(data, prefix='document', instance=instance,
                                initial={'invoice_date': timezone.localdate(), 'receipt_date': timezone.localdate(),
                                         'amount': initial_amount, 'source_system': 'REVENUE_SYS',
                                         'invoice_type': 'electronic', 'payer_name': contract.customer.name})
            if kind == 'invoice':
                details = InvoiceDetails(data, prefix='details', initial=[{
                    'item_name': selected[0].contract_line.charge_item if len(selected) == 1 else contract.name,
                    'amount': initial_amount,
                }])
                detail_choices = [('', '选择发票明细')]
                for index, detail_form in enumerate(details, 1):
                    name = detail_form['item_name'].value() or '未命名明细'
                    detail_choices.append((index, f'#{index} {name}'))
                for row_form in [*rows.forms, rows.empty_form]:
                    row_form.fields['new_line_no'].widget = django_forms.Select(
                        choices=detail_choices, attrs={'class': 'form-select'})
                rows.form_kwargs['new_detail_choices'] = detail_choices

        if data is not None:
            header_ok = header.is_valid()
            register_only = header_ok and header.cleaned_data.get('register_only', False)
            rows_ok = True if register_only else rows.is_valid()
            document_ok = document_form.is_valid() if document_form else True
            details_ok = details.is_valid() if details else True
            if header_ok and rows_ok and document_ok and details_ok:
                active_rows = [] if register_only else [f.cleaned_data.copy() for f in rows
                                                       if f.cleaned_data and not f.cleaned_data.get('DELETE')]
                detail_data = []
                if details:
                    remap = {}
                    for index, form in enumerate(details, 1):
                        if form.cleaned_data and not form.cleaned_data.get('DELETE'):
                            remap[index] = len(detail_data) + 1
                            detail_data.append({key: form.cleaned_data[key] for key in ('item_name', 'amount')})
                    for row in active_rows:
                        row['new_line_no'] = remap.get(row['new_line_no'])
                if not register_only and not active_rows:
                    error = '请至少选择一条应收并填写本次金额。'
                elif details and any(row['new_line_no'] is None for row in active_rows):
                    error = '分配行引用了不存在或已删除的发票明细序号。'
                else:
                    try:
                        document = document_form.instance if document_form else header.cleaned_data['source']
                        result = settle(contract=contract, kind=kind, mode=mode, document=document,
                                        invoice_lines=detail_data, rows=active_rows,
                                        operator=header.cleaned_data['operator'],
                                        batch=header.cleaned_data['approval_batch_no'],
                                        token=operation_key)
                    except ValidationError as exc:
                        error = '；'.join(exc.messages)
                    except IntegrityError:
                        error = '号码重复或数据已变化，未保存本次操作，请核对后重试。'
                    else:
                        return self.finish(request, contract, kind, result, return_url)

        choices = []
        for variant in ('existing', 'new'):
            create_perms = (
                ['netbox_contract.add_revenueinvoice', 'netbox_contract.add_revenueinvoiceline']
                if kind == 'invoice' else ['netbox_contract.add_revenuereceipt'])
            if variant == 'new' and not request.user.has_perms(create_perms):
                continue
            params = request.GET.copy()
            params['mode'] = variant
            choices.append({'mode': variant, 'url': request.path + '?' + params.urlencode()})
        return render(request, self.template_name, {
            'object': contract, 'kind': kind, 'mode': mode, 'header': header, 'rows': rows,
            'document_form': document_form, 'details': details, 'operation_token': token,
            'error': error, 'return_url': return_url, 'choices': choices, 'selected': selected,
            'has_targets': targets.exists(), 'source': source,
            'missing_invoice_details': kind == 'invoice' and source is not None and not source_details,
            'source_form_field': header['source'] if mode == 'existing' else None,
            'single_target': selected[0] if len(selected) == 1 else None,
            'sidebar_target': not selected,
            'source_details': source_details,
        })

    def finish(self, request, contract, kind, result, return_url):
        label = '发票' if kind == 'invoice' else '回款'
        verb = '关联' if kind == 'invoice' else '分配'
        if result['count']:
            messages.success(request, f'{label} {result["label"]} 已{verb} {result["count"]} 条应收，'
                                      f'金额 {result["amount"]}，该记录剩余可用金额 {result["remaining"]}。')
            parts = urlsplit(return_url)
            params = dict(parse_qsl(parts.query))
            params['settlement_line'] = result['target_ids'][0]
            return redirect(urlunsplit(('', '', parts.path, urlencode(params), parts.fragment)))
        messages.warning(request, f'{label} {result["label"]} 已登记，尚未关联本合同应收。请继续选择应收完成{verb}。')
        params = request.GET.copy()
        params['mode'] = 'existing'
        params['source'] = result['document_id']
        params['return_url'] = return_url
        return redirect(reverse('plugins:netbox_contract:revenuecontract_settlement',
                                kwargs={'pk': contract.pk, 'kind': kind}) + '?' + params.urlencode())
