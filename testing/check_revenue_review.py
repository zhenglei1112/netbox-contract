"""Exercise automated billing and review against the production Django model bodies."""
import ast
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

bootstrap = Path(__file__).with_name('check_engineering_pricing.py')
env = {'__file__': str(bootstrap), '__name__': 'review_model_bootstrap'}
exec(compile(bootstrap.read_text(encoding='utf-8').split('from django.db.models.signals import pre_delete')[0],
             str(bootstrap), 'exec'), env)
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Manager, QuerySet
from django.http import HttpResponseRedirect
from django.test import RequestFactory
from netbox_contract import models as m
from netbox_contract.review_views import ReviewView
from netbox_contract.services.revenue_review import generate_due, bill_version

views = ModuleType('netbox_contract.views')
views.__dict__.update(plugin_models=m, Decimal=Decimal, json=json, DjangoJSONEncoder=DjangoJSONEncoder)
tree = ast.parse((bootstrap.parents[1] / 'netbox_contract/views.py').read_text(encoding='utf-8-sig'))
node = next(n for n in tree.body if getattr(n, 'name', '') == '_persist_receivable_preview')
exec(compile(ast.Module(body=[node], type_ignores=[]), '<production persistence>', 'exec'), views.__dict__)
sys.modules[views.__name__] = views
today = date(2020, 2, 1)
user = SimpleNamespace(pk=10, has_perm=lambda p: True, has_perms=lambda p: True, get_username=lambda: 'reviewer')
factory = RequestFactory()
customer = m.RevenueCustomer.objects.create(name='customer', usci='REVIEW')
project = m.RevenueProject.objects.create(name='project', customer=customer)


def item(contract, code, kind, amount=100, when=today):
    version = contract.versions.get()
    line = m.RevenueContractLine.objects.create(contract=contract, contract_version=version,
        charge_item=code, project=project, pricing_mode='unit', unit_price=amount, quantity=1, unit='次',
        valid_from=date(2020, 1, 1), valid_to=date(2020, 1, 31) if kind == 'recurring' else None, status='active')
    fields = (dict(amount_method='recurring', billing_cycle='month', billing_direction='postpay', bill_generation_day=1)
              if kind == 'recurring' else dict(amount_method='fixed', fixed_amount=amount, receivable_date=when))
    return m.RevenueBillingRule.objects.create(contract_line=line, contract_version=version, rule_type=kind,
        status='effective', is_active=True, payment_term_days=30, **fields)


def post(bill, action, **values):
    bill.refresh_from_db()
    payload = {'bill': bill.pk, 'version': bill_version(bill, list(bill.lines.all())), 'action': action, **values}
    req = factory.post('/review/', payload)
    req.user, req.session = user, {}
    req._messages = FallbackStorage(req)
    with patch('netbox_contract.review_views.reverse', return_value='/review/'):
        response = ReviewView().post(req, bill.contract_id)
    assert isinstance(response, HttpResponseRedirect)
    return [str(msg) for msg in req._messages]


def run():
    for kind in ('milestone', 'recurring', 'framework', 'order', 'hybrid'):
        code = kind if kind != 'hybrid' else 'H' * 100
        contract = m.RevenueContract.objects.create(contract_type=kind, contract_code=code, customer=customer,
            sign_date=today, start_date=date(2020, 1, 1), status='draft')
        a = item(contract, 'service', 'recurring')
        b = item(contract, 'stage', 'milestone')
        item(contract, 'later', 'one_time', when=date(2020, 3, 1))
        assert generate_due(contract.pk, today) == (0, 0)
        contract.status = 'effective'
        contract.save()
        assert generate_due(contract.pk, today, user=user) == (1, 2)
        assert len(contract.receivable_bills.get().bill_code) <= 100
        assert generate_due(contract.pk, today) == (0, 0)
    bill = contract.receivable_bills.get()
    line = bill.lines.get(billing_rule=b)
    corrected = dict(line=line.pk, amount='90', receivable_date='2020-03-02', due_date='2020-03-31', reason='本期复核')
    assert '超出' in post(bill, 'correct', **{**corrected, 'amount': '101'})[0]
    line.sla_deduction = Decimal('5')
    line.save(update_fields=['sla_deduction'])
    assert 'SLA' in post(bill, 'correct', **{**corrected, 'amount': '4'})[0]
    stale = bill_version(bill, list(bill.lines.all()))
    assert '已保存' in post(bill, 'correct', **corrected)[0]
    line.refresh_from_db()
    bill.refresh_from_db()
    assert line.bill_id != bill.pk and bill.amount == 100 and line.bill.net_amount == 85
    assert line.bill.billing_period == '2020-03' and line.review_history[0]['before']['amount'] == '100.00'
    assert line.review_history[0]['user_id'] == user.pk and line.review_history[0]['reason'] == '本期复核'
    assert '已更新' in post(bill, 'confirm', version=stale)[0]
    assert generate_due(contract.pk, today) == (0, 0)
    # Move the only row back onto the existing draft and remove the empty source bill.
    empty_pk = line.bill_id
    original_restrict = QuerySet.restrict
    def restrict(queryset, actor, action):
        if action == 'delete':
            return queryset.none()
        return original_restrict(queryset, actor, action)

    with patch.object(QuerySet, 'restrict', restrict):
        try:
            outcome = post(line.bill, 'correct', **{**corrected, 'receivable_date': '2020-02-01',
                                                   'due_date': '2020-03-02'})
        except PermissionDenied:
            pass
        else:
            raise AssertionError(f'Object-level delete restriction was ignored: {outcome}')
    line.refresh_from_db()
    assert line.bill_id == empty_pk and len(line.review_history) == 1
    assert '已保存' in post(line.bill, 'correct', **{**corrected, 'receivable_date':'2020-02-01',
                                                   'due_date':'2020-03-02'})[0]
    assert not m.RevenueReceivableBill.objects.filter(pk=empty_pk).exists()
    bill.refresh_from_db()
    assert bill.net_amount == 185 and bill.lines.count() == 2
    # A late item appends to a draft and invalidates its previous review.
    stale = bill_version(bill, list(bill.lines.all()))
    item(contract, 'late', 'one_time')
    assert generate_due(contract.pk, today) == (0, 1)
    assert '已更新' in post(bill, 'confirm', version=stale)[0]
    with patch.object(user, 'has_perm', side_effect=lambda p: not p.endswith('change_revenuereceivableline')):
        try:
            post(bill, 'confirm')
        except PermissionDenied:
            pass
        else:
            raise AssertionError('Unauthorized review')
    previous_update = bill.last_updated
    assert '已确认' in post(bill, 'confirm')[0]
    bill.refresh_from_db()
    assert bill.last_updated > previous_update
    assert '不支持' in post(bill, 'correct', **corrected)[0]
    item(contract, 'late confirmed', 'one_time')
    assert generate_due(contract.pk, today) == (1, 1)
    assert '已作废' in post(bill, 'cancel')[0]
    assert generate_due(contract.pk, today) == generate_due(contract.pk, today) == (0, 0)
    assert '已重新生成' in post(bill, 'reopen')[0]
    assert '没有可重新出账' in post(bill, 'reopen')[0]
    assert generate_due(contract.pk, today) == (0, 0)
    new_bill = contract.receivable_bills.get(confirm_status='draft', lines__billing_rule=a)
    assert '已作废' in post(new_bill, 'cancel')[0]
    a.status = 'draft'
    a.save(update_fields=['status'])
    assert '已重新生成' in post(new_bill, 'reopen')[0]
    assert not new_bill.lines.filter(generation_paused=True).exists()
    assert not contract.receivable_bills.filter(lines__billing_rule=a, lines__status='active').exists()
    empty = m.RevenueReceivableBill.objects.create(
        bill_code='EMPTY', contract=contract, customer=customer, billing_period='2020-02',
        receivable_date=today, due_date=today, amount=0, net_amount=0, confirm_status='draft',
        invoice_status='uninvoiced', receipt_status='unpaid', ageing_status='not_due', risk_status='normal',
    )
    empty.confirm_status = 'confirmed'
    try:
        empty.save(update_fields=['confirm_status'])
    except ValidationError:
        pass
    else:
        raise AssertionError('An empty bill bypassed the review status guard')
    return contract


def render_review(contract):
    from django.test import override_settings
    loaders = [
        ('django.template.loaders.locmem.Loader', {'base/layout.html':
            '<!doctype html><html><head></head><body><main class="container">{% block content %}{% endblock %}</main></body></html>'}),
        ('django.template.loaders.filesystem.Loader', [str(bootstrap.parents[1] / 'netbox_contract/templates')]),
    ]
    request = factory.get('/review/')
    request.user = user
    with override_settings(TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates',
                                       'OPTIONS': {'loaders': loaders}}]), patch('django.urls.reverse',
                                       return_value='/calendar/'):
        html = ReviewView().get(request, contract.pk).content.decode()
        with patch.object(user, 'has_perm', side_effect=lambda permission: '.view_' in permission):
            read_only = ReviewView().get(request, contract.pk).content.decode()
            assert '系统计算' in read_only and 'id="correct-' not in read_only
    assert 'data-bs-target="#correct-' in html and '系统计算' in html
    return html


if __name__ == '__main__':
    with patch.object(Manager, 'restrict', lambda manager, *args: manager.all().restrict(*args), create=True), \
         patch.object(QuerySet, 'restrict', lambda qs, *args: qs, create=True):
        contract = run()
        html = render_review(contract)
        if '--render' in sys.argv:
            Path(sys.argv[sys.argv.index('--render') + 1]).write_text(html, encoding='utf-8')
    print('PASS: five contract types, three rules, hourly catch-up, late arrivals, draft revision, '
          'split/merge, stale review, caps, permissions, cancellation and replay')
