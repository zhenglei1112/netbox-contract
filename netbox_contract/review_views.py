from decimal import Decimal
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views import View

from .models import RevenueContract, RevenueReceivableBill as Bill, RevenueReceivableLine as Line
from .services.revenue_review import bill_version, check_amount, correct_line, generate_due

REVIEW_STATUSES = ('draft', 'confirmed', 'canceled')

class CorrectionForm(forms.Form):
    amount = forms.DecimalField(min_value=Decimal('0'), max_digits=14, decimal_places=2)
    receivable_date = forms.DateField()
    due_date = forms.DateField()
    reason = forms.CharField(max_length=500)


def permitted(user, model, action):
    if not user.has_perm(f'netbox_contract.{action}_{model._meta.model_name}'):
        return model.objects.none()
    return model.objects.restrict(user, action)


def require_all(user, bill, lines, action):
    if not permitted(user, Bill, action).filter(pk=bill.pk).exists():
        raise PermissionDenied
    ids = [l.pk for l in lines]
    if permitted(user, Line, action).filter(pk__in=ids).count() != len(ids):
        raise PermissionDenied


class ReviewView(View):
    def get(self, request, pk):
        contract = get_object_or_404(permitted(request.user, RevenueContract, 'view'), pk=pk)
        status = request.GET.get('status', 'draft')
        if status not in REVIEW_STATUSES:
            status = 'draft'
        bills = permitted(request.user, Bill, 'view').filter(contract=contract, confirm_status=status)
        visible = permitted(request.user, Line, 'view')
        groups = []
        for bill in bills.prefetch_related('lines__contract_line'):
            lines = list(bill.lines.all())
            if visible.filter(pk__in=[l.pk for l in lines]).count() != len(lines):
                continue
            editable = permitted(request.user, Bill, 'change').filter(pk=bill.pk).exists() and (
                permitted(request.user, Line, 'change').filter(pk__in=[l.pk for l in lines]).count() == len(lines))
            for line in lines:
                line.original = line.review_history[0]['before'] if line.review_history else {
                    'amount': line.amount, 'receivable_date': line.receivable_date.isoformat(),
                    'due_date': line.due_date.isoformat()}
                line.display_history = [
                    {**entry, 'timestamp': parse_datetime(entry['time'])}
                    for entry in line.review_history
                ]
            groups.append((bill, lines, bill_version(bill, lines), any(l.generation_paused for l in lines), editable))
        return render(request, 'netbox_contract/revenue_review.html',
                      {'object': contract, 'groups': groups, 'status': status})

    def post(self, request, pk):
        user = request.user
        action = request.POST.get('action')
        status = request.GET.get('status', 'draft')
        if status not in REVIEW_STATUSES:
            status = 'draft'
        url = reverse('plugins:netbox_contract:revenuecontract_review', kwargs={'pk': pk})
        if not request.POST.get('bill', '').isdecimal() or (
            action == 'correct' and not request.POST.get('line', '').isdecimal()
        ):
            messages.error(request, '请选择有效的账单和明细。')
            return HttpResponseRedirect(f'{url}?{urlencode({"status": status})}')
        try:
            with transaction.atomic():
                contract = get_object_or_404(permitted(user, RevenueContract, 'view').select_for_update(), pk=pk)
                bill = get_object_or_404(permitted(user, Bill, 'view'), contract=contract, pk=request.POST['bill'])
                status = bill.confirm_status
                lines = list(bill.lines.select_related('billing_rule', 'contract_line'))
                require_all(user, bill, lines, 'view')
                require_all(user, bill, lines, 'change')
                if request.POST.get('version') != bill_version(bill, lines):
                    raise ValidationError('账单已更新，请重新核对。')
                if action == 'reopen' and bill.confirm_status == 'canceled':
                    if not user.has_perms(['netbox_contract.add_revenuereceivablebill',
                        'netbox_contract.add_revenuereceivableline', 'netbox_contract.add_revenuebillingsegment']):
                        raise PermissionDenied
                    _, count = generate_due(pk, timezone.localdate(), reopen=bill.pk, user=user)
                elif action == 'correct' and bill.confirm_status == 'draft':
                    line = get_object_or_404(permitted(user, Line, 'change'), bill=bill, pk=request.POST['line'])
                    form = CorrectionForm(request.POST)
                    if not form.is_valid():
                        raise ValidationError('请填写有效的金额、应收日、到期日和修正原因（限 500 字）。')
                    target = correct_line(bill, line, form.cleaned_data, user)
                    target_lines = list(target.lines.all())
                    require_all(user, target, target_lines, 'view')
                    require_all(user, target, target_lines, 'change')
                elif (action == 'confirm' and bill.confirm_status == 'draft') or (
                    action == 'cancel' and bill.confirm_status in ('draft', 'confirmed')
                ):
                    if action == 'confirm':
                        if not any(line.status == 'active' for line in lines):
                            raise ValidationError('账单没有可确认的有效明细。')
                        for line in lines:
                            if line.status == 'active':
                                check_amount(line, line.amount)
                    if hasattr(bill, 'snapshot'):
                        bill.snapshot()
                    bill.confirm_status = 'confirmed' if action == 'confirm' else 'canceled'
                    bill._review_authorized = True
                    try:
                        bill.save(update_fields=['confirm_status', 'last_updated'])
                    finally:
                        del bill._review_authorized
                else:
                    raise ValidationError('当前账单状态不支持此操作。')
            if action == 'reopen':
                if count:
                    messages.success(request, f'已重新生成 {count} 条草稿明细。')
                    status = 'draft'
                else:
                    messages.info(request, '已结束不再适用或已有有效明细的原批次暂停。')
            else:
                messages.success(request, {'correct': '本期修正已保存。', 'confirm': '账单已确认。',
                                          'cancel': '账单已作废。'}[action])
                status = {'confirm': 'confirmed', 'cancel': 'canceled'}.get(action, 'draft')
        except ValidationError as exc:
            messages.error(request, '，'.join(exc.messages))
        return HttpResponseRedirect(f'{url}?{urlencode({"status": status})}')
