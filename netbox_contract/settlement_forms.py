"""Forms for the contract settlement workflow (never global object selectors)."""

from decimal import Decimal

from django import forms
from django.forms import formset_factory

from . import models as m
from .services.revenue_settlement import remaining, total


def visible(model, user):
    if not user.has_perm(f'netbox_contract.view_{model._meta.model_name}'):
        return model.objects.none()
    return model.objects.all().restrict(user, 'view')


def style(form):
    for field in form.fields.values():
        field.widget.attrs['class'] = 'form-select' if isinstance(field.widget, forms.Select) else 'form-control'


def target_label(line, kind):
    item = line.contract_line
    return (f'{item.charge_item} · {line.canonical_period or line.bill.billing_period} · '
            f'{item.project} / {item.revenue_order or "无订单"} · 剩余 {remaining(line, kind):.2f}')


class BalanceSelect(forms.Select):
    def __init__(self, balance, *args, **kwargs):
        self.balance = balance
        super().__init__(*args, **kwargs)

    def create_option(self, name, value, label, selected, index, **kwargs):
        option = super().create_option(name, value, label, selected, index, **kwargs)
        if hasattr(value, 'instance'):
            option['attrs']['data-balance'] = f'{self.balance(value.instance):.2f}'
            if hasattr(value.instance, 'receivable_line_id'):
                option['attrs']['data-target-line'] = str(value.instance.receivable_line_id)
        return option


class SettlementHeaderForm(forms.Form):
    source = forms.ModelChoiceField(queryset=m.RevenueInvoice.objects.none(), label='选择已有记录', required=False)
    operator = forms.CharField(label='经办人', max_length=100)
    approval_batch_no = forms.CharField(label='审批批次号', max_length=100)
    register_only = forms.BooleanField(label='仅登记，稍后关联', required=False)

    def __init__(self, *args, contract, user, kind, mode, **kwargs):
        super().__init__(*args, **kwargs)
        model = m.RevenueInvoice if kind == 'invoice' else m.RevenueReceipt
        self.fields['source'].queryset = visible(model, user).filter(customer=contract.customer).order_by('-pk')
        self.fields['source'].label = '选择已有发票' if kind == 'invoice' else '选择已有回款'
        if kind == 'invoice':
            def invoice_label(obj):
                used = total(m.RevenueInvoiceMapping.objects.filter(invoice_line__invoice=obj), 'mapped_amount')
                return f'{obj} / 总额 {obj.amount:.2f} / 可用 {obj.amount - used:.2f}'
            self.fields['source'].label_from_instance = invoice_label
        else:
            self.fields['source'].label_from_instance = lambda obj: (
                f'{obj} / 到账 {obj.amount:.2f} / 可用 '
                f'{obj.amount - total(obj.allocations, "allocated_amount"):.2f}')
        self.fields['source'].widget = BalanceSelect(
            (lambda obj: obj.amount - total(m.RevenueInvoiceMapping.objects.filter(
                invoice_line__invoice=obj), 'mapped_amount')) if kind == 'invoice' else
            (lambda obj: obj.amount - total(obj.allocations, 'allocated_amount')))
        self.fields['source'].widget.choices = self.fields['source'].choices
        if mode == 'existing':
            self.fields['source'].required = True
            self.fields.pop('register_only')
        else:
            self.fields.pop('source')
        style(self)
        if 'register_only' in self.fields:
            self.fields['register_only'].widget.attrs['class'] = 'form-check-input'


class InvoiceDocumentForm(forms.ModelForm):
    amount = forms.DecimalField(label='发票总额', min_value=Decimal('0.01'), max_digits=14, decimal_places=2)

    class Meta:
        model = m.RevenueInvoice
        fields = ('invoice_code', 'invoice_type', 'invoice_date', 'amount', 'source_system')
        labels = {'invoice_code': '发票号码', 'invoice_type': '发票类型', 'invoice_date': '开票日期',
                  'amount': '发票总额', 'source_system': '来源系统'}
        widgets = {'invoice_date': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)


class ReceiptDocumentForm(forms.ModelForm):
    amount = forms.DecimalField(label='到账总额', min_value=Decimal('0.01'), max_digits=14, decimal_places=2)

    class Meta:
        model = m.RevenueReceipt
        fields = ('bank_flow_no', 'receipt_date', 'payer_name', 'amount', 'source_system')
        labels = {'bank_flow_no': '银行流水号', 'receipt_date': '到账日期', 'payer_name': '付款方',
                  'amount': '到账总额', 'source_system': '来源系统'}
        widgets = {'receipt_date': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)


class InvoiceDetailForm(forms.Form):
    item_name = forms.CharField(label='收费内容', max_length=200)
    amount = forms.DecimalField(label='明细金额', min_value=Decimal('0.01'), max_digits=14, decimal_places=2)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style(self)


class SettlementRowForm(forms.Form):
    receivable_line = forms.ModelChoiceField(label='目标应收', queryset=m.RevenueReceivableLine.objects.none())
    invoice_line = forms.ModelChoiceField(label='发票明细', queryset=m.RevenueInvoiceLine.objects.none())
    new_line_no = forms.IntegerField(label='新发票明细序号', min_value=1, initial=1)
    invoice_mapping = forms.ModelChoiceField(label='对应发票（可留空）', required=False,
                                            queryset=m.RevenueInvoiceMapping.objects.none())
    amount = forms.DecimalField(label='本次金额', min_value=Decimal('0.01'), max_digits=14, decimal_places=2)

    def __init__(self, *args, targets, user, kind, mode, source=None, new_detail_choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['receivable_line'].queryset = targets
        self.fields['receivable_line'].widget = BalanceSelect(lambda obj: remaining(obj, kind))
        self.fields['receivable_line'].widget.choices = self.fields['receivable_line'].choices
        self.fields['receivable_line'].label_from_instance = lambda obj: target_label(obj, kind)
        if kind == 'invoice':
            self.fields.pop('invoice_mapping')
            if mode == 'new':
                self.fields.pop('invoice_line')
                if new_detail_choices is not None:
                    self.fields['new_line_no'].widget = forms.Select(choices=new_detail_choices)
            else:
                self.fields.pop('new_line_no')
                self.fields['invoice_line'].queryset = visible(m.RevenueInvoiceLine, user).filter(invoice=source)
                self.fields['invoice_line'].widget = BalanceSelect(
                    lambda obj: obj.amount - total(obj.receivable_mappings, 'mapped_amount'))
                self.fields['invoice_line'].widget.choices = self.fields['invoice_line'].choices
                self.fields['invoice_line'].label_from_instance = lambda obj: (
                    f'#{obj.line_no} {obj.item_name} / 金额 {obj.amount:.2f} / '
                    f'可用 {obj.amount - total(obj.receivable_mappings, "mapped_amount"):.2f}')
        else:
            self.fields.pop('invoice_line')
            self.fields.pop('new_line_no')
            self.fields['invoice_mapping'].queryset = visible(m.RevenueInvoiceMapping, user).filter(
                receivable_line__in=targets, status='active')
            self.fields['invoice_mapping'].widget = BalanceSelect(
                lambda obj: obj.mapped_amount - total(obj.receipt_allocations, 'allocated_amount'))
            self.fields['invoice_mapping'].widget.choices = self.fields['invoice_mapping'].choices
            self.fields['invoice_mapping'].label_from_instance = lambda obj: (
                f'{obj.invoice_line} / 应收#{obj.receivable_line_id} / 可核销 '
                f'{obj.mapped_amount - total(obj.receipt_allocations, "allocated_amount"):.2f}')
        style(self)
        self.fields['amount'].widget.attrs['data-settlement-amount'] = '1'

    def clean(self):
        data = super().clean()
        line, amount = data.get('receivable_line'), data.get('amount')
        kind = 'invoice' if 'invoice_mapping' not in self.fields else 'receipt'
        if line and amount and amount > remaining(line, kind):
            self.add_error('amount', '超过该应收剩余金额。')
        mapping = data.get('invoice_mapping')
        if mapping and line and mapping.receivable_line_id != line.pk:
            self.add_error('invoice_mapping', '所选发票映射不属于该应收。')
        return data


SettlementRows = formset_factory(SettlementRowForm, extra=0, can_delete=True, max_num=100,
                                 validate_max=True, absolute_max=100)
InvoiceDetails = formset_factory(InvoiceDetailForm, extra=0, can_delete=True, min_num=1,
                                 validate_min=True, max_num=100, validate_max=True, absolute_max=100)
