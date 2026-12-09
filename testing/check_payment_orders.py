"""Exercise the actual substring query on SQLite without a NetBox installation."""
import ast
import importlib.util
import re
from decimal import Decimal
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from django.conf import settings

if not settings.configured:
    settings.configure(
        INSTALLED_APPS=['django.contrib.auth', 'django.contrib.contenttypes'],
        DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
    )

import django
django.setup()

from django.db import connection, models
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.views import View
from django.template import Context, Engine, Library
from django.test import RequestFactory


class Order(models.Model):
    number = models.CharField(max_length=100)
    contract_id = models.IntegerField()
    visible = models.BooleanField(default=True)

    class Meta:
        app_label = 'payment_filter_check'


source = Path(__file__).resolve().parents[1] / 'netbox_contract' / 'contract_order_filters.py'
tree = ast.parse(source.read_text(encoding='utf-8'))
service_source = source.parent / 'services/payment_orders.py'
spec = importlib.util.spec_from_file_location('payment_order_checks', service_source)
service = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service)
matching_payment_orders = service.matching_payment_orders
payment_order_validation = service.payment_order_validation


class PaymentOrderValidationTests(unittest.TestCase):
    def order(self, amount, removed=None, stage='payment', number='OA-001'):
        return SimpleNamespace(acceptance_form_data={'settlement_amount': amount},
                               acceptance_removed_at=removed, stage=stage, number=number)

    def validate(self, amount, orders):
        return payment_order_validation(SimpleNamespace(amount=Decimal(amount), number='OA-001'), orders)

    def test_multiple_orders_sum_exactly_without_float_rounding(self):
        result = self.validate('0.30', [self.order('0.10'), self.order('0.20')])
        self.assertEqual(result['status'], 'matched')
        self.assertEqual(result['total'], Decimal('0.30'))

    def test_extracts_all_complete_numbers_and_reports_only_missing_numbers(self):
        result = payment_order_validation(SimpleNamespace(
            amount=Decimal('100'), number='付款 Y-GD2611K63E、y-gd2611w01a、Y-GD2611W01A',
        ), [self.order('100', number='Y-GD2611K63E')])
        self.assertEqual(result['missing_numbers'], ['Y-GD2611W01A'])
        self.assertEqual(result['status'], 'matched')

    def test_number_pattern_accepts_configurable_codes_and_legacy_numbers(self):
        title = 'Y-GD2611K63E；Y-GD2611W01A；Y-GD2611D99B；Y-GD2611763C；Y-GD261163E'
        result = payment_order_validation(SimpleNamespace(amount=Decimal('0'), number=title), [])
        self.assertEqual(result['missing_numbers'], title.split('；'))

    def test_does_not_extract_invalid_numbers_or_truncated_ascii_identifiers(self):
        for title in ('Y-GD2613K63E', 'Y-GD2611K00E', 'Y-GD2611K63F',
                      'XY-GD2611K63E', 'Y-GD2611K63E9', '普通付款 20261163'):
            with self.subTest(title=title):
                result = payment_order_validation(SimpleNamespace(amount=Decimal('0'), number=title), [])
                self.assertEqual(result['missing_numbers'], [])

    def test_existing_number_matching_is_case_insensitive(self):
        result = payment_order_validation(SimpleNamespace(
            amount=Decimal('100'), number='付款y-gd2611k63e的费用',
        ), [self.order('100', number='Y-GD2611K63E')])
        self.assertEqual(result['missing_numbers'], [])

    def test_mismatch_in_both_directions(self):
        for payment, difference in [('120', '20'), ('80', '-20')]:
            result = self.validate(payment, [self.order('40'), self.order('60')])
            self.assertEqual(result['status'], 'mismatch')
            self.assertEqual(result['difference'], Decimal(difference))

    def test_missing_removed_and_invalid_amounts_cannot_pass(self):
        for order in [self.order(None), self.order(''), self.order('invalid'),
                      self.order('NaN'), self.order('Infinity'), self.order('0', removed='today'),
                      SimpleNamespace(acceptance_form_data=None, acceptance_removed_at=None,
                                      stage='payment', number='OA-001')]:
            result = self.validate('0', [order])
            self.assertEqual(result['status'], 'incomplete')
            self.assertEqual(result['missing'], 1)
            self.assertIsNone(result['total'])

    def test_no_matches_do_not_pass_even_for_zero_payment(self):
        result = self.validate('0', [])
        self.assertEqual(result['status'], 'unmatched')
        self.assertFalse(result['stage_valid'])

    def test_all_orders_must_be_in_payment_application_stage(self):
        for stage in ('ordering', 'acceptance', ''):
            with self.subTest(stage=stage):
                result = self.validate('100', [self.order('40'), self.order('60', stage=stage)])
                self.assertEqual(result['status'], 'matched')
                self.assertFalse(result['stage_valid'])
                self.assertEqual(result['stage_invalid'], 1)
        result = self.validate('100', [self.order('40'), self.order('60')])
        self.assertTrue(result['stage_valid'])
        self.assertEqual(result['stage_invalid'], 0)

    def test_stage_check_is_independent_of_missing_amounts(self):
        result = self.validate('100', [self.order(None, stage='acceptance'), self.order('100')])
        self.assertEqual(result['missing'], 1)
        self.assertEqual(result['stage_invalid'], 1)

    def test_zero_acceptance_amount_is_valid(self):
        self.assertEqual(self.validate('0', [self.order('0')])['status'], 'matched')

    def test_all_table_data_is_checked_despite_pagination(self):
        import django_tables2 as tables
        from django.test import RequestFactory
        class OrderTable(tables.Table):
            acceptance_form_data = tables.Column()
        orders = [self.order('1.25') for _ in range(30)]
        orders[0].stage = 'acceptance'
        table = OrderTable(orders)
        tables.RequestConfig(RequestFactory().get('/?page=2'), paginate={'per_page': 25}).configure(table)
        self.assertEqual(len(table.page.object_list), 5)
        result = self.validate('37.50', table.data)
        self.assertEqual(result['status'], 'matched')
        self.assertEqual(result['total'], Decimal('37.50'))
        self.assertEqual(result['stage_invalid'], 1)
        self.assertFalse(result['stage_valid'])


class PaymentOrderQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with connection.schema_editor() as editor:
            editor.create_model(Order)

    @classmethod
    def tearDownClass(cls):
        with connection.schema_editor() as editor:
            editor.delete_model(Order)

    def setUp(self):
        Order.objects.all().delete()
        for number in ('OA-001', 'OA-002', 'OA-003', 'OA-001-extra', '', '工单_10%'):
            Order.objects.create(number=number, contract_id=1)
        Order.objects.create(number='OA-001', contract_id=2)
        Order.objects.create(number='OA-001', contract_id=1, visible=False)

    def match(self, number):
        orders = Order.objects.filter(contract_id=1, visible=True)
        return set(matching_payment_orders(orders, number).values_list('number', flat=True))

    def test_multiple_full_order_numbers_match_without_widening_scope(self):
        orders = Order.objects.filter(contract_id=1, visible=True)
        result = matching_payment_orders(orders, '付款 OA-001、OA-002 第一期')
        self.assertEqual(list(result.values_list('number', flat=True)), ['OA-001', 'OA-002'])

    def test_reverse_substring_does_not_match(self):
        self.assertEqual(self.match('OA-00'), set())

    def test_matching_ignores_case_like_existing_oa_payment_lookup(self):
        self.assertEqual(self.match('付款 oa-001'), {'OA-001'})

    def test_empty_payment_or_unrelated_number_matches_nothing(self):
        self.assertEqual(self.match(''), set())
        self.assertEqual(self.match('一次性建设费'), set())

    def test_wildcards_are_literal_order_number_characters(self):
        self.assertEqual(self.match('付款工单_10%第一期'), {'工单_10%'})
        self.assertEqual(self.match('付款工单X100第一期'), set())


class PaymentOrderAccessTests(unittest.TestCase):
    def setUp(self):
        self.contract = SimpleNamespace(pk=1)
        self.invoice = SimpleNamespace(number='OA-001')
        self.get_object = Mock(side_effect=[self.contract, self.invoice])
        self.contract_model = Mock()
        self.invoice_model = Mock()
        self.oa_views = Mock()
        self.oa_tables = Mock()
        self.render = Mock()
        self.validation = Mock(return_value={'status': 'matched'})
        namespace = {
            'PermissionRequiredMixin': PermissionRequiredMixin, 'View': View,
            'PermissionDenied': PermissionDenied, 'Http404': Http404,
            'apps': SimpleNamespace(is_installed=lambda name: True,
                                    get_app_config=lambda name: SimpleNamespace(name='netbox_oa')),
            'Contract': self.contract_model, 'Invoice': self.invoice_model,
            'get_object_or_404': self.get_object, 'render': self.render,
            'import_module': lambda name: self.oa_views if name.endswith('contract_views') else self.oa_tables,
            'matching_payment_orders': Mock(return_value='filtered orders'),
            'payment_order_validation': self.validation,
        }
        view = next(node for node in tree.body if isinstance(node, ast.ClassDef))
        exec(compile(ast.Module(body=[view], type_ignores=[]), str(source), 'exec'), namespace)
        self.view = namespace['ContractPaymentOrdersView']()
        self.request = SimpleNamespace(user=Mock(), GET={'payment': '5'})

    def test_payment_query_checks_object_visibility_and_contract_membership(self):
        self.view.get(self.request, 1)
        self.contract_model.objects.restrict.assert_called_once_with(self.request.user, 'view')
        self.invoice_model.objects.restrict.assert_called_once_with(self.request.user, 'view')
        self.invoice_model.objects.restrict.return_value.filter.assert_called_once_with(contracts=self.contract)
        self.invoice_model.objects.restrict.return_value.filter.return_value.exclude.assert_called_once_with(template=True)
        self.oa_views.contract_orders.assert_called_once_with(self.request.user, 1)
        self.oa_tables.contract_order_table.assert_called_once_with(self.request, 'filtered orders')
        self.validation.assert_called_once_with(
            self.invoice, self.oa_tables.contract_order_table.return_value.data,
        )
        self.assertEqual(self.render.call_args.args[2]['payment_validation'], {'status': 'matched'})

    def test_payment_visibility_permission_is_required(self):
        self.request.user.has_perm.return_value = False
        with self.assertRaises(PermissionDenied):
            self.view.get(self.request, 1)
        self.invoice_model.objects.restrict.assert_not_called()

    def test_invalid_payment_id_returns_not_found(self):
        self.request.GET['payment'] = 'invalid'
        with self.assertRaises(Http404):
            self.view.get(self.request, 1)

    def test_clear_returns_all_visible_contract_orders(self):
        self.request.GET = {}
        self.view.get(self.request, 1)
        self.invoice_model.objects.restrict.assert_not_called()
        self.oa_tables.contract_order_table.assert_called_once_with(
            self.request, self.oa_views.contract_orders.return_value,
        )
        self.validation.assert_not_called()


class PaymentOrderFilterHeaderTests(unittest.TestCase):
    def badge(self, html, name):
        return re.search(r'<span data-payment-validation="' + name + r'".*?</span>', html, re.S).group()

    def render_header(self, payment, validation=None):
        template = source.parent / 'templates/netbox_contract/inc/payment_orders.html'
        header = '<h5' + template.read_text(encoding='utf-8').split('<h5', 1)[1].split('</h5>', 1)[0] + '</h5>'
        return Engine().from_string(header).render(Context({
            'payment': payment, 'oa_table': SimpleNamespace(paginator=SimpleNamespace(count=2)),
            'payment_validation': validation,
        }))

    def test_filtered_header_has_blue_badge_and_global_clear_in_title_row(self):
        html = self.render_header(SimpleNamespace(number='OA-001<script>'))
        self.assertIn('badge text-bg-info ms-2', html)
        self.assertIn('data-contract-clear-filters', html)
        self.assertIn('mdi mdi-filter-remove-outline', html)
        self.assertIn('btn btn-sm btn-outline-secondary', html)
        self.assertIn('OA-001&lt;script&gt;', html)
        self.assertIn('匹配 2 条工单', html)
        self.assertIn('justify-content-between', html)

    def test_unfiltered_header_has_no_filter_hint_or_clear(self):
        html = self.render_header(None)
        self.assertNotIn('badge', html)
        self.assertNotIn('data-contract-clear-filters', html)

    def test_validation_result_and_amounts_render_inline(self):
        payment = SimpleNamespace(number='OA-001', amount=Decimal('120.00'))
        for status, color, label in [('matched', 'success', '金额：通过'),
                                     ('mismatch', 'danger', '金额：未通过'),
                                     ('incomplete', 'warning', '无法校验'),
                                     ('unmatched', 'warning', '无匹配工单')]:
            html = self.render_header(payment, {
                'status': status, 'total': Decimal('100.00') if status != 'incomplete' else None,
                'difference': Decimal('20'), 'missing': 1,
                'stage_invalid': 0, 'stage_valid': status != 'unmatched',
            })
            badge = self.badge(html, 'amount')
            self.assertIn('text-bg-' + color, badge)
            self.assertIn(label, badge)
            self.assertIn('付款 120.00', badge)
            self.assertIn('工单合计', badge)
            if status == 'mismatch':
                self.assertIn('差额 20.00', html)

    def test_stage_failure_has_independent_flag(self):
        for status in ('matched', 'mismatch', 'incomplete'):
            html = self.render_header(SimpleNamespace(number='OA-001', amount=Decimal('100')), {
                'status': status, 'total': Decimal('100'), 'difference': Decimal('0'),
                'missing': 1, 'stage_invalid': 2, 'stage_valid': False,
            })
            badge = self.badge(html, 'stage')
            self.assertIn('text-bg-danger', badge)
            self.assertIn('工单状态：未通过', badge)
            self.assertIn('2 条工单未处于付款申请阶段', badge)
            self.assertIn('text-bg-success', self.badge(html, 'orders'))
            if status == 'matched':
                self.assertIn('text-bg-success', self.badge(html, 'amount'))

    def test_missing_order_numbers_do_not_change_other_flags(self):
        html = self.render_header(SimpleNamespace(number='Y-GD2611K63E、Y-GD2611W01A', amount=Decimal('100')), {
            'status': 'matched', 'total': Decimal('100'), 'stage_valid': True,
            'stage_invalid': 0, 'missing_numbers': ['Y-GD2611W01A'],
        })
        badge = self.badge(html, 'orders')
        self.assertIn('text-bg-danger', badge)
        self.assertIn('全部工单对应：未通过', badge)
        self.assertIn('未找到对应工单：Y-GD2611W01A', badge)
        self.assertIn('text-bg-success', self.badge(html, 'stage'))
        self.assertIn('text-bg-success', self.badge(html, 'amount'))

    def test_flags_are_ordered_and_all_pass_independently(self):
        html = self.render_header(SimpleNamespace(number='OA-001', amount=Decimal('100')), {
            'status': 'matched', 'total': Decimal('100'), 'stage_valid': True,
            'stage_invalid': 0, 'missing_numbers': [],
        })
        self.assertEqual(re.findall(r'data-payment-validation="([^"]+)"', html),
                         ['orders', 'stage', 'amount'])
        for name, label in [('orders', '全部工单对应：通过'), ('stage', '工单状态：通过'),
                            ('amount', '金额：通过')]:
            badge = self.badge(html, name)
            self.assertIn('text-bg-success', badge)
            self.assertIn(label, badge)

    def test_no_orders_does_not_show_any_passed_flag(self):
        html = self.render_header(SimpleNamespace(number='OA-001', amount=Decimal('0')), {
            'status': 'unmatched', 'total': Decimal('0'), 'stage_valid': False,
            'stage_invalid': 0, 'missing_numbers': [],
        })
        self.assertIn('全部工单对应：未通过', self.badge(html, 'orders'))
        self.assertIn('工单状态：无法校验', self.badge(html, 'stage'))
        self.assertIn('金额：无法校验', self.badge(html, 'amount'))
        self.assertNotIn('text-bg-success', html)


class PaymentOrderPaginationTests(unittest.TestCase):
    def test_fragment_pagination_preserves_payment_filters_and_resolves_prefixed_page_field(self):
        table_tags = Library()
        table_tags.simple_tag(lambda table, template: '', name='render_table')
        oa_tags = Library()

        @oa_tags.simple_tag
        def oa_table_query(request, field, page):
            query = request.GET.copy()
            query[field] = page
            return '?' + query.urlencode()

        engine = Engine()
        engine.template_libraries.update(django_tables2=table_tags, oa_filters=oa_tags)
        template_path = source.parent / 'templates/netbox_contract/inc/payment_orders.html'
        template = engine.from_string(template_path.read_text(encoding='utf-8'))
        request = RequestFactory().get('/contracts/1/payment-orders/', {
            'payment': '5', 'oa_orders-sort': 'number', 'oa_orders-page': '2',
        })
        table = SimpleNamespace(
            prefixed_page_field='oa_orders-page',
            page=SimpleNamespace(
                number=2, has_other_pages=True, has_previous=True, has_next=True,
                previous_page_number=1, next_page_number=3,
            ),
            paginator=SimpleNamespace(num_pages=3, count=60),
        )
        html = template.render(Context({'request': request, 'oa_table': table}))
        for page in (1, 3):
            self.assertIn(
                f'data-payment-orders-url="{request.path}?payment=5&amp;oa_orders-sort=number&amp;oa_orders-page={page}"',
                html,
            )


if __name__ == '__main__':
    unittest.main()
