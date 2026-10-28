"""One status-color source for revenue lists, details and templates."""

from django.utils.html import format_html


MODEL_STATUS_CHOICES = {
    'RevenueProject': 'RevenueProjectStatusChoices',
    'RevenueContract': 'RevenueContractStatusChoices',
    'RevenueOrder': 'RevenueOrderStatusChoices',
    'RevenueContractVersion': 'RevenueApprovalStatusChoices',
    'RevenueContractLine': 'RevenueLineStatusChoices',
    'RevenueBillingRule': 'RevenueApprovalStatusChoices',
    'RevenueReceivableLine': 'RevenueLineStatusActiveChoices',
    'RevenueInvoiceMapping': 'RevenueMappingStatusChoices',
    'RevenueReceipt': 'RevenueReceiptMatchStatusChoices',
    'RevenueReceiptAllocation': 'RevenueActiveStatusChoices',
}
FIELD_STATUS_CHOICES = {
    'sync_status': 'RevenueSyncStatusChoices', 'confirm_status': 'RevenueConfirmStatusChoices',
    'invoice_status': 'RevenueInvoiceStatusChoices', 'receipt_status': 'RevenueReceiptStatusChoices',
    'ageing_status': 'RevenueAgeingStatusChoices', 'risk_status': 'RevenueRiskStatusChoices',
    'coordination_status': 'RevenueCoordinationStatusChoices',
}


def color_badge(label, color):
    # Tabler supplies light/dark theme variants for these named colors.
    tone = {'grey': 'secondary', 'gray': 'secondary', 'muted': 'secondary',
            'success': 'green', 'warning': 'yellow', 'danger': 'red', 'info': 'cyan'}.get(color, color)
    if tone not in {'secondary', 'green', 'yellow', 'orange', 'red', 'blue', 'cyan', 'purple'}:
        tone = 'secondary'
    return format_html('<span class="badge bg-{}-lt text-{}">{}</span>', tone, tone, label)


def status_badge(record, field_name='status', label=None):
    value = getattr(record, field_name, '')
    display = getattr(record, f'get_{field_name}_display', None)
    display_label = display() if callable(display) else (display or value or '未知')
    choice_name = MODEL_STATUS_CHOICES.get(type(record).__name__) if field_name == 'status' else FIELD_STATUS_CHOICES.get(field_name)
    color = 'grey'
    if choice_name:
        from . import models
        for choice in getattr(models, choice_name).CHOICES:
            if choice[0] == value:
                color = choice[2] if len(choice) > 2 else 'grey'
                if display is None:
                    display_label = choice[1]
                break
    return color_badge(label if label is not None else display_label, color)


def make_status_renderer(field_name, *, plain=False):
    def render(record):
        if plain:
            display = getattr(record, f'get_{field_name}_display', None)
            return display() if callable(display) else getattr(record, field_name, '')
        return status_badge(record, field_name)
    return render


def forecast_badge(batch):
    if batch.is_billable:
        return color_badge('待生成账单 (可出账)', 'green')
    if batch.skip_reason_code == 'already_exists':
        confirmed = batch.status == 'confirmed'
        return color_badge('已生成应收 · 已确认' if confirmed else '已生成应收 · 草稿',
                           'green' if confirmed else 'grey')
    if batch.status == 'pending_date':
        return color_badge(batch.skip_reason or '待补日期', 'yellow')
    if batch.skip_reason_code in ('stage_cap_exceeded', 'invalid_stage_amount', 'invalid_stage_batch',
                                   'negative_stage_delta', 'receivable_outside_validity'):
        return color_badge(batch.skip_reason, 'red')
    if batch.is_future:
        return color_badge(f'未来应收 ({batch.billing_period or "未到期"})', 'cyan')
    return color_badge(batch.skip_reason or batch.status, 'grey')


def preview_badge(row):
    if row.get('calendar_state') == 'generated':
        label = '已生成应收 · 已确认' if row.get('confirm_status') == 'confirmed' else '已生成应收 · 草稿'
        return status_badge(row['bill'], 'confirm_status', label)
    if row.get('batch'):
        return forecast_badge(row['batch'])
    return color_badge(row.get('status_label', '待补日期'), 'yellow')
