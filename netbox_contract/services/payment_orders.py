"""Shared payment/order checks for display and submission validation."""

from decimal import Decimal, InvalidOperation
from importlib import import_module
import re

from django.apps import apps
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, OuterRef, Subquery, Value
from django.db.models.functions import Lower, StrIndex
from django.utils import timezone


# maintenance_numbering.issue_number() issues YYMM + 01..99 + A..E;
# draft_number() inserts an optional one-character contract type code.
ORDER_NUMBER_PATTERN = re.compile(
    r'(?<![A-Z0-9])Y-GD[0-9]{2}(?:0[1-9]|1[0-2])[A-Z0-9]?'
    r'(?:0[1-9]|[1-9][0-9])[A-E](?![A-Z0-9])',
    re.IGNORECASE,
)


def matching_payment_orders(orders, payment_number):
    # Search for the full order number inside the payment number, not the reverse.
    return orders.exclude(number='').annotate(
        payment_number_position=StrIndex(Lower(Value(payment_number)), Lower(F('number'))),
    ).filter(payment_number_position__gt=0)


def payment_order_validation(payment, orders):
    """Check amounts and stages across all visible matching orders."""
    total = Decimal('0')
    count = missing = stage_invalid = 0
    found_numbers = set()
    for order in orders:
        count += 1
        found_numbers.add(order.number.upper())
        if order.stage != 'payment':
            stage_invalid += 1
        data = order.acceptance_form_data
        value = data.get('settlement_amount') if isinstance(data, dict) else None
        try:
            amount = Decimal(str(value))
        except InvalidOperation:
            amount = None
        if order.acceptance_removed_at is not None or amount is None or not amount.is_finite():
            missing += 1
        else:
            total += amount
    complete = count > 0 and missing == 0
    difference = payment.amount - total if complete else None
    return {
        'total': total if complete or count == 0 else None,
        'missing': missing,
        'difference': difference,
        'stage_invalid': stage_invalid,
        'stage_valid': count > 0 and stage_invalid == 0,
        'missing_numbers': list(dict.fromkeys(
            number.upper() for number in ORDER_NUMBER_PATTERN.findall(payment.number or '')
            if number.upper() not in found_numbers
        )),
        'status': ('unmatched' if not count else 'incomplete' if missing else
                   'matched' if difference == 0 else 'mismatch'),
    }


def _requires_payment_order_workflow(payment):
    return (not payment.template and not (payment.number or '').startswith('日常')
            and payment.status in {'已提交', '已支付'})


def validate_payment_submission(payment):
    """Validate entry into 已提交 or 已支付 using pending M2M values."""
    if not _requires_payment_order_workflow(payment):
        return
    if payment.pk and type(payment).objects.filter(pk=payment.pk, status=payment.status).exists():
        return
    action = '提交付款' if payment.status == '已提交' else '确认付款已支付'
    if not apps.is_installed('netbox_oa'):
        raise ValidationError({'status': f'无法{action}：未启用服务工单插件，无法进行工单校验。'})

    pending = getattr(payment, '_m2m_values', {})
    if 'contracts' in pending:
        contracts = pending['contracts']
    else:
        contracts = payment.contracts.all() if payment.pk else []
    contract_ids = [contract.pk for contract in contracts]
    order_model = apps.get_model('netbox_oa', 'MaintenanceOrder')
    document_model = apps.get_model('netbox_oa', 'MaintenanceDocument')
    # Enforce the invariant against all associated records, even when the
    # editing user cannot view some orders or acceptance documents.
    acceptance = document_model.objects.filter(
        order_id=OuterRef('pk'), material='acceptance', kind='form',
    ).order_by('-version', '-pk')
    orders = matching_payment_orders(
        order_model.objects.filter(contract_id__in=contract_ids), payment.number,
    ).annotate(
        acceptance_form_data=Subquery(acceptance.values('form_data')[:1]),
        acceptance_removed_at=Subquery(acceptance.values('removed_at')[:1]),
    )
    if payment.amount is None:
        raise ValidationError({'amount': f'{action}前必须填写付款金额。'})
    result = payment_order_validation(payment, orders)
    errors = []
    if result['missing_numbers']:
        errors.append(f'无法{action}：未找到对应工单：' + '、'.join(result['missing_numbers']) + '。')
    if result['status'] == 'unmatched':
        errors.append(f'无法{action}：未匹配到服务工单，请检查付款编号及关联合同。')
    elif result['status'] == 'incomplete':
        errors.append(f"无法{action}：{result['missing']} 条服务工单缺少有效验收金额。")
    elif result['status'] == 'mismatch':
        errors.append(
            f"无法{action}：付款金额 {payment.amount:.2f} 与服务工单金额合计 "
            f"{result['total']:.2f} 不一致（差额 {result['difference']:.2f}）。"
        )
    if result['stage_invalid']:
        errors.append(f"无法{action}：{result['stage_invalid']} 条服务工单未处于付款申请阶段。")
    if errors:
        raise ValidationError({'status': errors})
    return result


def payment_submission_comment(payment, order, order_count, total, actor, operated_at):
    """Describe the validated payment and this order's single workflow transition."""
    current = order.steps_snapshot[order.current_position]['name']
    next_position = order.current_position + 1
    next_step = (order.steps_snapshot[next_position]['name']
                 if next_position < len(order.steps_snapshot) else '流程完成')
    actor_name = actor.get_full_name().strip() or actor.get_username()
    return (
        f'付款{payment.status}，校验通过，自动流转。\n\n'
        f'付款编号：{payment.number}\n'
        f'付款金额：{payment.amount:.2f} 元\n'
        f'关联工单：共 {order_count} 条，编号均已对应\n'
        '工单状态：全部处于付款申请阶段\n'
        f'工单金额合计：{total:.2f} 元\n'
        f'本次流转：{current} → {next_step}\n'
        f'操作人：{actor_name}\n'
        f'操作时间：{timezone.localtime(operated_at):%Y-%m-%d %H:%M:%S}'
    )


@transaction.atomic
def save_payment_and_advance(payment, save, actor):
    """Advance submitted payments or finish paid payments atomically with OA."""
    previous_status = None
    if payment.pk:
        previous_status = type(payment).objects.select_for_update().filter(
            pk=payment.pk,
        ).values_list('status', flat=True).first()
    transitioning = (_requires_payment_order_workflow(payment)
                     and previous_status != payment.status)
    if not transitioning:
        return save(), []

    pending = getattr(payment, '_m2m_values', {})
    contracts = pending.get('contracts')
    if contracts is None:
        contracts = payment.contracts.all() if payment.pk else []
    order_model = apps.get_model('netbox_oa', 'MaintenanceOrder')
    task_model = apps.get_model('netbox_oa', 'MaintenanceTask')
    orders = list(matching_payment_orders(
        order_model.objects.select_for_update().filter(contract_id__in=[item.pk for item in contracts]),
        payment.number,
    ).order_by('pk'))
    # Recheck after acquiring locks, before either payment or workflow is saved.
    validation = validate_payment_submission(payment)
    instance = save()
    services = import_module(f"{apps.get_app_config('netbox_oa').name}.maintenance_services")
    advanced = []
    operated_at = timezone.now()
    for order in orders:
        task = task_model.objects.filter(
            order_id=order.pk, position=order.current_position, status='pending',
        ).first()
        if order.status != 'active' or order.stage != 'payment' or task is None:
            raise ValidationError(f'工单 {order.number} 没有可推进的付款申请任务，请刷新后重试。')
        node = order.steps_snapshot[order.current_position]
        if instance.status == '已支付' and (
            node.get('key') != 'payment_eip' or order.current_position != len(order.steps_snapshot) - 1
        ):
            raise ValidationError(f'工单 {order.number} 尚未到最后的付款环节，不能确认付款已支付。')
        options = {}
        if instance.status == '已支付':
            options['external_reference'] = f'NetBox付款记录 #{instance.pk}（已支付）：{instance.number}'
        try:
            services.complete_task(
                pk=task.pk, actor=actor, comment=payment_submission_comment(
                    instance, order, len(orders), validation['total'], actor, operated_at,
                ), **options,
            )
        except ValidationError as exc:
            raise ValidationError(f"工单 {order.number} 推进失败：{'；'.join(exc.messages)}") from exc
        except PermissionDenied as exc:
            raise PermissionDenied(f'工单 {order.number} 推进失败：{exc}') from exc
        order.refresh_from_db()
        if instance.status == '已支付' and order.status != 'completed':
            raise ValidationError(f'工单 {order.number} 未完成流程，付款状态未修改。')
        next_step = ('流程完成' if order.status == 'completed' else
                     order.steps_snapshot[order.current_position]['name'])
        advanced.append(f'{order.number} → {next_step}')
    return instance, advanced


