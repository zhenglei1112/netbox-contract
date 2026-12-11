from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from django.http import QueryDict
from django.test import SimpleTestCase
from django.urls import resolve, reverse

from netbox_contract import views


class DisplayBill(SimpleNamespace):
    def get_confirm_status_display(self):
        return self.confirm_status


def _row(*, project_id, period, status, risk, amount, order_id=''):
    project = SimpleNamespace(pk=project_id)
    project.__str__ = lambda self: f'Project {project_id}'
    contract_line = SimpleNamespace(
        project=project,
        revenue_order=SimpleNamespace(pk=1, order_code=order_id) if order_id else None,
    )
    bill = DisplayBill(confirm_status='confirmed')
    amount = Decimal(str(amount))
    return {
        'contract_line': contract_line,
        'bill': bill,
        'billing_period': period,
        'is_confirmed': True,
        'confirm_status': 'confirmed',
        'collection_status': status,
        'collection_status_label': status,
        'risk_level': risk,
        'net_amount': amount,
        'mapped_amount': amount / 2,
        'receipted_amount': Decimal('0'),
        'unreceived_amount': amount,
    }


class RevenueContractEventDetailTests(SimpleTestCase):
    def setUp(self):
        self.rows = [
            _row(
                project_id=1,
                period='2026-01',
                status='overdue',
                risk='danger',
                amount='100',
                order_id='ORD-001',
            ),
            _row(
                project_id=2,
                period='2026-02',
                status='paid',
                risk='success',
                amount='200',
            ),
        ]

    def test_filters_rows_and_recalculates_visible_totals(self):
        params = QueryDict('event_project=1&event_period=2026-01&event_status=overdue&event_risk=danger')

        detail = views._build_revenue_contract_event_detail(self.rows, params)

        self.assertEqual(detail['filtered_count'], 1)
        self.assertEqual(detail['total_count'], 2)
        self.assertEqual(detail['totals']['receivable'], Decimal('100'))
        self.assertEqual(detail['totals']['unreceived'], Decimal('100'))
        self.assertEqual(detail['rows'][0]['detail_order_key'], 'order:1')
        linked = QueryDict(detail['query_string'])
        self.assertEqual(linked['event_project'], '1')
        self.assertEqual(linked['event_status'], 'overdue')

    def test_periodic_contract_hides_future_forecasts_by_default_and_supports_toggle(self):
        from datetime import date
        from netbox_contract.services.revenue_generation import ReceivableBatch

        contract_line = self.rows[0]['contract_line']
        future_batch = ReceivableBatch(
            idempotent_key='rec-line-1-cycle-20990101-20990131',
            contract_line_id=1,
            contract_line=contract_line,
            billing_rule_ids=(1,),
            rule=SimpleNamespace(pk=1),
            rule_type='recurring',
            service_start=date(2099, 1, 1),
            service_end=date(2099, 1, 31),
            canonical_cycle_start=date(2099, 1, 1),
            canonical_cycle_end=date(2099, 1, 31),
            billing_period='2099-01',
            amount=Decimal('500'),
            receivable_date=date(2099, 2, 1),
            due_date=date(2099, 3, 3),
            schedule_state='firm',
            can_generate=False,
            skip_reason_code='not_due',
            skip_reason='未到出账日期',
        )
        recurring_contract = SimpleNamespace(contract_type='recurring')
        milestone_contract = SimpleNamespace(contract_type='milestone')

        # 周期性合同默认隐藏未来预测
        hidden = views._build_revenue_contract_event_detail(
            self.rows,
            QueryDict(''),
            forecast_batches=[future_batch],
            contract=recurring_contract,
        )
        self.assertFalse(hidden['include_future'])
        self.assertEqual(hidden['hidden_future_count'], 1)
        self.assertEqual(hidden['filtered_count'], 2)
        self.assertEqual(hidden['totals']['receivable'], Decimal('300'))
        self.assertEqual(hidden['totals']['forecast'], Decimal('0'))

        # 周期性合同开启包含未来预测后显示，且金额口径隔离
        shown = views._build_revenue_contract_event_detail(
            self.rows,
            QueryDict('event_include_future=1'),
            forecast_batches=[future_batch],
            contract=recurring_contract,
        )
        self.assertTrue(shown['include_future'])
        self.assertEqual(shown['hidden_future_count'], 0)
        self.assertEqual(shown['filtered_count'], 3)
        self.assertEqual(shown['totals']['receivable'], Decimal('300'))
        self.assertEqual(shown['totals']['forecast'], Decimal('500'))
        self.assertEqual(QueryDict(shown['query_string'])['event_include_future'], '1')

        # 阶段性合同同样默认隐藏未来预测，开启开关后显示
        stage_default = views._build_revenue_contract_event_detail(
            self.rows,
            QueryDict(''),
            forecast_batches=[future_batch],
            contract=milestone_contract,
        )
        self.assertFalse(stage_default['include_future'])
        self.assertEqual(stage_default['hidden_future_count'], 1)
        self.assertEqual(stage_default['filtered_count'], 2)
        self.assertEqual(stage_default['totals']['forecast'], Decimal('0'))

        stage_shown = views._build_revenue_contract_event_detail(
            self.rows,
            QueryDict('event_include_future=1'),
            forecast_batches=[future_batch],
            contract=milestone_contract,
        )
        self.assertTrue(stage_shown['include_future'])
        self.assertEqual(stage_shown['hidden_future_count'], 0)
        self.assertEqual(stage_shown['filtered_count'], 3)
        self.assertEqual(stage_shown['totals']['forecast'], Decimal('500'))

    def test_contract_event_export_has_dedicated_permission_protected_route(self):
        url = reverse(
            'plugins:netbox_contract:revenuecontract_event_export',
            kwargs={'pk': 7},
        )
        match = resolve(url)
        view = views.RevenueContractEventExportView()

        self.assertEqual(
            url,
            '/plugins/contracts/revenue/contracts/7/events/export/',
        )
        self.assertIs(match.func.view_class, views.RevenueContractEventExportView)
        self.assertEqual(
            view.get_required_permission(),
            'netbox_contract.view_revenuecontract',
        )

    def test_template_uses_auto_apply_filters_and_filtered_rows(self):
        template_path = Path(__file__).parents[1] / 'templates' / 'netbox_contract' / 'revenue_contract.html'
        source = template_path.read_text(encoding='utf-8')

        self.assertIn('class="rev-event-filter-bar"', source)
        self.assertIn('{% for row in detail.rows %}', source)
        self.assertIn('{% for row in ws.chain_rows %}', source)
        self.assertIn('revenuecontract_event_export', source)
        self.assertNotIn('应用筛选', source)
        for field in (
            'event_project',
            'event_order',
            'event_period',
            'event_status',
            'event_risk',
        ):
            self.assertIn(f'name="{field}"', source)

    def test_template_renders_unified_timeline_with_direct_filters_and_drilldown(self):
        template_path = Path(__file__).parents[1] / 'templates' / 'netbox_contract' / 'revenue_contract.html'
        source = template_path.read_text(encoding='utf-8')

        self.assertIn('timeline=revenue_timeline', source)
        self.assertIn('id="receivable-timeline"', source)
        self.assertIn('{% for item in timeline.filters %}', source)
        self.assertIn('item.query_string', source)
        self.assertIn('data-bs-target="#{{ node.event_dom_id }}"', source)
        self.assertIn("node.date_certainty == 'pending_date'", source)
