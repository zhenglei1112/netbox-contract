"""Conditional field presentation; domain validation remains on the server."""

from django.urls import reverse


def _selection(form, field, model):
    selected = form[field].value()
    if isinstance(selected, model):
        return selected
    try:
        return model.objects.filter(pk=selected).first() if selected else None
    except (ValueError, TypeError):
        return None


def _conditional(form, name, modes, *, required=False):
    field = form.fields[name]
    field.required = required
    field.widget.attrs.update(
        {'data-pricing-modes': ' '.join(modes), 'data-pricing-required': 'true' if required else 'false'}
    )


def configure_line_form(form):
    from ..models import RevenueContract

    field = form.fields['pricing_mode']
    field.widget.attrs['data-pricing-selector'] = 'line'
    form.fields['contract'].widget.attrs['data-pricing-contract'] = ''
    form.fields['contract'].widget.attrs['data-pricing-api'] = reverse(
        'plugins-api:netbox_contract-api:revenuecontract-detail', kwargs={'pk': 0}
    )
    if not form.instance.pk:
        field.choices = [('', '请选择计价方式'), *field.choices]
        contract = _selection(form, 'contract', RevenueContract)
        default = {'milestone': 'fixed', 'order': 'fixed', 'recurring': 'unit'}.get(
            contract.contract_type if contract else '', ''
        )
        if not form.is_bound:
            form.initial['pricing_mode'] = form.initial.get('pricing_mode') or default
    mode = form['pricing_mode'].value()
    _conditional(form, 'agreed_amount', ('fixed',), required=mode == 'fixed')
    for name in ('unit_price', 'quantity', 'unit'):
        _conditional(form, name, ('unit',), required=mode in ('unit',))
        form.fields[name].widget.attrs['data-pricing-required'] = 'true'
    form.fields['agreed_amount'].widget.attrs['data-pricing-required'] = 'true'
    form.fields['charge_item'].label = '合同项名称'
    form.fields['pricing_mode'].help_text = '阶段工程选固定总价；周期性收费选单价数量；混合合同分合同项配置。'


def configure_rule_form(form):
    field = form.fields['amount_method']
    field.widget.attrs['data-pricing-selector'] = 'rule'
    form.fields['contract_line'].widget.attrs['data-pricing-line'] = ''
    form.fields['contract_line'].widget.attrs['data-pricing-api'] = reverse(
        'plugins-api:netbox_contract-api:revenuecontractline-detail', kwargs={'pk': 0}
    )
    allowed = (
        ('recurring', 'fixed', 'percentage')
        if form['rule_type'].value() == 'recurring' else ('fixed', 'percentage')
    )
    field.choices = [c for c in field.choices if c[0] in allowed]
    if not form.instance.pk and not form.is_bound:
        form.initial['amount_method'] = 'recurring' if form['rule_type'].value() == 'recurring' else 'fixed'
    method = form['amount_method'].value()
    _conditional(form, 'fixed_amount', ('fixed',), required=method == 'fixed')
    _conditional(form, 'milestone_percentage', ('percentage',), required=method == 'percentage')
    for name in ('unit_price', 'quantity'):
        _conditional(form, name, ('recurring',))
    field.help_text = '每条规则对应一笔金额和一个应收日期；分期收款请设置多条规则。'
