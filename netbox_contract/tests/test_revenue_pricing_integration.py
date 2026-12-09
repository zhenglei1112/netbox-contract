"""Run with NetBox's Django test runner and PostgreSQL (not the standalone fast runner)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from netbox_contract.api.serializers import RevenueContractLineSerializer, RevenueBillingRuleSerializer
from netbox_contract.forms import RevenueContractLineForm, RevenueBillingRuleForm
from netbox_contract.models import (
    RevenueBillingRule,
    RevenueContract,
    RevenueContractLine,
    RevenueContractVersion,
    RevenueCustomer,
    RevenueProject,
    RevenueReceivableLine,
)
from netbox_contract.views import generate_receivables_for_contract


D = Decimal


def fixtures():
    customer = RevenueCustomer.objects.create(
        name='工程测试客户',
        usci='ENGINEERING-TEST',
        customer_type='enterprise',
        sales_owner='sales',
        business_owner='business',
    )
    project = RevenueProject.objects.create(
        name='工程测试',
        customer=customer,
        project_type='fiber',
        status='in_progress',
        project_manager='manager',
        sales_owner='sales',
        business_owner='business',
    )
    contract = RevenueContract.objects.create(
        contract_code='ENGINEERING-TEST',
        name='工程测试合同',
        customer=customer,
        contract_type='milestone',
        our_party='我方',
        customer_party='客户',
        sign_date=date(2020, 1, 1),
        start_date=date(2020, 1, 1),
        total_amount=D('1000000'),
        status='effective',
        sales_owner='sales',
        business_owner='business',
        source_system='REVENUE_SYS',
    )
    version = contract.versions.get(version_code='初始版本')
    version.version_code = 'V1'
    version.save(update_fields=['version_code'])
    line = RevenueContractLine.objects.create(
        contract=contract,
        contract_version=version,
        project=project,
        charge_item='包干工程',
        product_category='construction',
        pricing_mode='fixed',
        agreed_amount=D('1000000'),
        valid_from=date(2020, 1, 1),
        valid_to=date(2020, 12, 31),
        status='active',
    )
    rule = RevenueBillingRule.objects.create(
        contract_line=line,
        contract_version=version,
        rule_type='milestone',
        amount_method='fixed', fixed_amount=D('200000'),
        receivable_date=date(2020, 1, 10),
        status='effective',
        proration_rule='none',
        rounding_precision='2',
        payment_term_days=30,
    )
    return contract, line, rule


class EngineeringPricingIntegrationTestCase(TestCase):
    def test_automatic_billing_records_failure_and_continues(self):
        from netbox_contract import jobs

        first = self.contract
        second = RevenueContract.objects.create(
            contract_code='ENGINEERING-RETRY', name='Retry', customer=first.customer,
            sign_date=first.sign_date, start_date=first.start_date, status='effective',
        )
        runner = SimpleNamespace(job=SimpleNamespace(save=Mock()))
        with patch.object(jobs, 'generate_due', side_effect=[ValueError('simulated failure'), (1, 2)]) as generate:
            with self.assertLogs(jobs.__name__, level='ERROR'), self.assertRaises(RuntimeError):
                jobs.RevenueBillingJob.run(runner)

        self.assertEqual([call.args[0] for call in generate.call_args_list], [first.pk, second.pk])
        self.assertEqual(runner.job.data, {
            'created_bills': 1, 'created_lines': 2,
            'failed_contracts': [{'contract': first.contract_code, 'error': 'simulated failure'}],
        })
        runner.job.save.assert_called_once_with(update_fields=['data'])

    def setUp(self):
        self.contract, self.line, self.rule = fixtures()

    def test_add_pages_render_real_netbox_templates(self):
        admin = get_user_model().objects.create_user(
            username='pricing-template-admin',
            is_superuser=True,
            is_staff=True,
        )
        self.client.force_login(admin)
        pages = (
            ('revenuecontractline_add', {'contract': self.contract.pk}, 'revenue_pricing_form.js'),
            ('revenuebillingrule_add', {'contract_line': self.line.pk}, 'billing_rule_form.js'),
        )
        for route, query, script in pages:
            url = reverse(f'plugins:netbox_contract:{route}')
            for headers in ({}, {'HTTP_HX_REQUEST': 'true'}):
                with self.subTest(route=route, htmx=bool(headers)):
                    response = self.client.get(url, query, **headers)
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, script)
                    self.assertContains(response, 'name="contract')

    def test_actual_form_saves_fixed_price_without_quantity_fields(self):
        form = RevenueContractLineForm(
            data={
                'contract': self.contract.pk,
                'contract_version': self.line.contract_version_id,
                'project': self.line.project_id,
                'charge_item': '新包干工程',
                'product_category': 'construction',
                'pricing_mode': 'fixed',
                'agreed_amount': '1000',
                'valid_from': '2020-01-01',
                'status': 'active',
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        saved = form.save()
        self.assertIsNone(saved.unit_price)
        self.assertIsNone(saved.quantity)
        self.assertEqual(saved.calculated_amount, D('1000'))

    def test_actual_recurring_form_accepts_hidden_recurring_amount_method(self):
        unit_line = RevenueContractLine.objects.create(
            contract=self.contract,
            contract_version=self.line.contract_version,
            project=self.line.project,
            charge_item='周期服务',
            product_category='maintenance',
            pricing_mode='unit',
            unit_price=D('100'),
            quantity=D('2'),
            unit='项',
            valid_from=date(2020, 1, 1),
            status='active',
        )
        form = RevenueBillingRuleForm(
            data={
                'contract_line': unit_line.pk,
                'rule_type': 'recurring',
                'amount_method': 'recurring',
                'billing_cycle': 'month',
                'billing_cycle_mode': 'calendar',
                'billing_direction': 'postpay',
                'bill_generation_day': 15,
                'payment_term_days': 30,
                'proration_rule': 'none',
                'rounding_precision': '2',
                'status': 'effective',
                'is_active': True,
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().amount_method, 'recurring')

    def test_api_patch_merges_fields_and_freezes_generated_rule(self):
        invalid = RevenueContractLineSerializer(self.line, data={'unit_price': '1'}, partial=True)
        self.assertFalse(invalid.is_valid())
        generate_receivables_for_contract(self.contract, '2020-01')
        changed = RevenueContractLineSerializer(self.line, data={'agreed_amount': '2000000'}, partial=True)
        self.assertFalse(changed.is_valid())
        patch = RevenueBillingRuleSerializer(self.rule, data={'receivable_date': '2020-01-11'}, partial=True)
        self.assertFalse(patch.is_valid())




    def test_removed_record_routes_are_unregistered(self):
        from django.urls import NoReverseMatch
        for name in (
            'plugins:netbox_contract:revenuetriggerrecord_list',
            'plugins:netbox_contract:revenuetriggerrecord_add',
            'plugins-api:netbox_contract-api:revenuetriggerrecord-list',
            'plugins:netbox_contract:revenueadjustmentrecord_list',
            'plugins:netbox_contract:revenueadjustmentrecord_add',
            'plugins-api:netbox_contract-api:revenueadjustmentrecord-list',
        ):
            with self.subTest(route=name), self.assertRaises(NoReverseMatch):
                reverse(name)


@skipUnless(connection.vendor == 'postgresql', 'Row-lock concurrency checks require PostgreSQL')
class EngineeringPricingConcurrencyTestCase(TransactionTestCase):
    def setUp(self):
        self.contract, self.line, self.rule = fixtures()

    def test_concurrent_rule_changes_cannot_reprice_billed_stage(self):
        generate_receivables_for_contract(self.contract, '2020-01')
        barrier = Barrier(2)
        def update(_):
            close_old_connections()
            try:
                rule = RevenueBillingRule.objects.get(pk=self.rule.pk)
                rule.fixed_amount = D('700000')
                barrier.wait(timeout=10)
                try:
                    rule.save()
                    return True
                except ValidationError:
                    return False
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(update, range(2))), [False, False])
        self.rule.refresh_from_db()
        self.assertEqual(self.rule.fixed_amount, D('200000'))

    def test_concurrent_generation_creates_one_financial_fact(self):
        barrier = Barrier(2)

        def generate(_):
            close_old_connections()
            try:
                contract = RevenueContract.objects.get(pk=self.contract.pk)
                barrier.wait(timeout=10)
                from netbox_contract.services.revenue_review import generate_due
                generate_due(contract.pk, date(2020, 1, 31))
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(generate, range(2)))
        self.assertEqual(RevenueReceivableLine.objects.filter(status='active').count(), 1)
        self.assertEqual(RevenueReceivableLine.objects.get(status='active').amount, D('200000'))
