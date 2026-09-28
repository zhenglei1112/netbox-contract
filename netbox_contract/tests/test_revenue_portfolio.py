from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase

from netbox_contract.services.revenue_portfolio import build_revenue_portfolio


def _event(*, contract_id, due_date, net, mapped, received):
    net = Decimal(str(net))
    mapped = Decimal(str(mapped))
    received = Decimal(str(received))
    return {
        'is_confirmed': True,
        'bill': SimpleNamespace(contract_id=contract_id),
        'due_date': due_date,
        'net_amount': net,
        'mapped_amount': mapped,
        'receipted_amount': received,
        'unreceived_amount': net - received,
    }


def _track(*, contract_id, amount, planned_date=None, trigger_type='fixed_date', events=None, status='effective'):
    version = SimpleNamespace(trigger_type=trigger_type, planned_date=planned_date)
    return {
        'plan': SimpleNamespace(contract_id=contract_id, status=status),
        'current_version': version,
        'current_amount': Decimal(str(amount)),
        'effective_due_date': planned_date,
        'events': list(events or ()),
    }


class RevenuePortfolioTests(TestCase):
    def setUp(self):
        self.today = date(2026, 1, 15)
        self.events = [
            _event(contract_id=1, due_date=date(2026, 1, 10), net=100, mapped=70, received=20),
            _event(contract_id=1, due_date=date(2026, 1, 20), net=100, mapped=75, received=25),
        ]
        self.tracks = {
            'tracks': [
                _track(contract_id=2, amount=200, planned_date=date(2026, 1, 30)),
                _track(contract_id=3, amount=300, trigger_type='trigger_offset'),
                _track(
                    contract_id=4,
                    amount=400,
                    planned_date=date(2026, 2, 5),
                    trigger_type='estimated_date',
                ),
                _track(
                    contract_id=5,
                    amount=500,
                    planned_date=date(2026, 2, 20),
                    events=[{'event_key': 'already-realized'}],
                ),
            ]
        }

    def test_time_bands_are_non_overlapping_and_do_not_repeat_realized_plans(self):
        result = build_revenue_portfolio(self.events, self.tracks, today=self.today)
        bands = {band['key']: band for band in result['bands']}

        self.assertEqual(bands['overdue']['amount'], Decimal('80'))
        self.assertEqual(bands['next_7_days']['amount'], Decimal('75'))
        self.assertEqual(bands['days_8_30']['amount'], Decimal('600'))
        self.assertEqual(bands['pending_trigger']['amount'], Decimal('300'))
        self.assertEqual(result['totals']['future_planned'], Decimal('600'))
        self.assertEqual(result['totals']['contract_count'], 4)

    def test_pending_trigger_is_not_assigned_an_invented_month(self):
        result = build_revenue_portfolio(self.events, self.tracks, today=self.today)

        self.assertEqual(result['totals']['pending_trigger'], Decimal('300'))
        self.assertNotIn(Decimal('300'), [month['total'] for month in result['months']])

    def test_month_segments_reconcile_to_month_total(self):
        result = build_revenue_portfolio(self.events, self.tracks, today=self.today)
        january = result['months'][0]
        february = result['months'][1]

        self.assertEqual(january['received'], Decimal('45'))
        self.assertEqual(january['invoiced_unreceived'], Decimal('50'))
        self.assertEqual(january['uninvoiced'], Decimal('225'))
        self.assertEqual(january['overdue'], Decimal('80'))
        self.assertEqual(january['total'], Decimal('400'))
        self.assertEqual(sum(segment['amount'] for segment in january['segments']), january['total'])
        self.assertEqual(january['detail_count'], 3)
        self.assertEqual(sum(detail['amount'] for detail in january['details']), january['total'])
        self.assertEqual(
            sum(detail['received_amount'] for detail in january['details']),
            january['received'],
        )
        self.assertEqual(february['uncertain'], Decimal('400'))
        self.assertEqual(february['details'][0]['kind'], 'planned')
        self.assertTrue(february['details'][0]['uncertain'])

    def test_closed_or_canceled_plans_are_excluded(self):
        tracks = {
            'tracks': [
                _track(contract_id=1, amount=100, planned_date=date(2026, 1, 20), status='closed'),
                _track(contract_id=2, amount=200, planned_date=date(2026, 1, 20), status='canceled'),
            ]
        }

        result = build_revenue_portfolio([], tracks, today=self.today)

        self.assertFalse(result['has_data'])
        self.assertEqual(result['totals']['future_planned'], Decimal('0'))

    def test_band_details_explain_formed_and_pending_amounts(self):
        result = build_revenue_portfolio(self.events, self.tracks, today=self.today)
        bands = {band['key']: band for band in result['bands']}

        overdue_detail = bands['overdue']['details'][0]
        pending_detail = bands['pending_trigger']['details'][0]
        self.assertEqual(overdue_detail['kind'], 'formed')
        self.assertEqual(overdue_detail['amount'], Decimal('80'))
        self.assertEqual(overdue_detail['schedule_status'], '逾期 5 天')
        self.assertEqual(pending_detail['kind'], 'planned')
        self.assertIsNone(pending_detail['due_date'])
        self.assertEqual(pending_detail['schedule_status'], '待条件触发')

    def test_band_details_are_capped_for_page_safety(self):
        result = build_revenue_portfolio(
            self.events,
            self.tracks,
            today=self.today,
            detail_limit=1,
        )
        band = next(item for item in result['bands'] if item['key'] == 'days_8_30')

        self.assertEqual(band['detail_count'], 2)
        self.assertTrue(band['details_truncated'])
        self.assertEqual(len(band['details']), 1)

        january = result['months'][0]
        self.assertEqual(january['detail_count'], 3)
        self.assertTrue(january['details_truncated'])
        self.assertEqual(len(january['details']), 1)

    def test_coordination_status_aggregated_in_portfolio(self):
        events = [
            {
                'is_confirmed': True,
                'bill': SimpleNamespace(contract_id=1, coordination_status='ready', expected_pay_date=date(2026, 1, 25)),
                'due_date': date(2026, 1, 28),
                'net_amount': Decimal('100'),
                'mapped_amount': Decimal('0'),
                'receipted_amount': Decimal('0'),
                'unreceived_amount': Decimal('100'),
                'coordination_status': 'ready',
                'coordination_status_label': '已协调·可回款',
                'expected_pay_date': date(2026, 1, 25),
            },
            {
                'is_confirmed': True,
                'bill': SimpleNamespace(contract_id=2, coordination_status='pending'),
                'due_date': date(2026, 2, 5),
                'net_amount': Decimal('200'),
                'mapped_amount': Decimal('0'),
                'receipted_amount': Decimal('0'),
                'unreceived_amount': Decimal('200'),
                'coordination_status': 'pending',
                'coordination_status_label': '待协调/跟进中',
            },
        ]
        result = build_revenue_portfolio(events, {'tracks': []}, today=self.today)
        self.assertEqual(result['totals']['ready_to_collect'], Decimal('100'))
        self.assertEqual(result['totals']['ready_to_collect_count'], 1)

        band = next(b for b in result['bands'] if b['key'] == 'days_8_30')
        detail = next(d for d in band['details'] if d['amount'] == Decimal('100'))
        self.assertEqual(detail['coordination_status'], 'ready')
        self.assertEqual(detail['expected_pay_date'], date(2026, 1, 25))

    def test_coordination_status_filter_excludes_unmatched_and_preserves_plans(self):
        # 测试：当筛选 ready 时，不匹配 ready 的应收被过滤，未形成账单的计划不计入 ready
        events = [
            {
                'is_confirmed': True,
                'bill': SimpleNamespace(contract_id=1, coordination_status='ready'),
                'due_date': date(2026, 1, 25),
                'net_amount': Decimal('500'),
                'mapped_amount': Decimal('0'),
                'receipted_amount': Decimal('100'),
                'unreceived_amount': Decimal('400'),
                'coordination_status': 'ready',
            },
            {
                'is_confirmed': True,
                'bill': SimpleNamespace(contract_id=2, coordination_status='pending'),
                'due_date': date(2026, 1, 25),
                'net_amount': Decimal('300'),
                'mapped_amount': Decimal('0'),
                'receipted_amount': Decimal('300'),
                'unreceived_amount': Decimal('0'),
                'coordination_status': 'pending',
            },
        ]
        # 传入一个已在外部与 events 完成去重的 plan track（金额 100，计划日期 2026-02-01）
        tracks = [
            {
                'plan': SimpleNamespace(contract_id=3, status='effective'),
                'current_version': SimpleNamespace(planned_date=date(2026, 2, 1), trigger_type='fixed_date'),
                'current_amount': Decimal('100'),
                'effective_due_date': date(2026, 2, 1),
                'events': [],
                'status': 'effective',
                'status_label': '计划中',
            }
        ]
        # 1. 未筛选协同状态时，包含 ready 和 pending，且包含未来计划 100
        all_res = build_revenue_portfolio(events, {'tracks': tracks}, today=self.today)
        self.assertEqual(all_res['totals']['open_receivable'], Decimal('400'))
        self.assertEqual(all_res['totals']['future_planned'], Decimal('100'))

        # 2. 筛选 ready 时：仅显示 ready 账单的未收金额 400，未形成账单的普通计划 100 不计入 ready
        ready_res = build_revenue_portfolio(
            events, {'tracks': tracks}, today=self.today, coordination_status='ready'
        )
        self.assertEqual(ready_res['totals']['open_receivable'], Decimal('400'))
        self.assertEqual(ready_res['totals']['future_planned'], Decimal('0'))
        self.assertEqual(ready_res['totals']['ready_to_collect'], Decimal('400'))
        self.assertEqual(ready_res['totals']['ready_to_collect_count'], 1)
        self.assertEqual(len(ready_res['bands'][2]['details']), 1)  # 仅一条 ready 账单明细

        # 3. 筛选 disputed（客户争议）时：无匹配应收，可回款指标应统一为 0，不再显示 ready 时的 400
        disputed_res = build_revenue_portfolio(
            events, {'tracks': tracks}, today=self.today, coordination_status='disputed'
        )
        self.assertEqual(disputed_res['totals']['open_receivable'], Decimal('0'))
        self.assertEqual(disputed_res['totals']['future_planned'], Decimal('0'))
        self.assertEqual(disputed_res['totals']['ready_to_collect'], Decimal('0'))
        self.assertEqual(disputed_res['totals']['ready_to_collect_count'], 0)

        # 4. 若该计划已形成应收（events 非空），无论是否筛选 ready，该计划均已被去重，绝不重复计入
        completed_track = [
            {
                'plan': SimpleNamespace(contract_id=3, status='effective'),
                'current_version': SimpleNamespace(planned_date=date(2026, 2, 1), trigger_type='fixed_date'),
                'current_amount': Decimal('100'),
                'effective_due_date': date(2026, 2, 1),
                'events': [{'event_key': 'REC-1'}],
                'status': 'effective',
            }
        ]
        dedup_res = build_revenue_portfolio(
            events, {'tracks': completed_track}, today=self.today, coordination_status='ready'
        )
        self.assertEqual(dedup_res['totals']['future_planned'], Decimal('0'))
