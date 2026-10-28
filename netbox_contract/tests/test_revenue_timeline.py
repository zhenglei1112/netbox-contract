from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase

from netbox_contract.services.revenue_timeline import (
    build_revenue_timeline,
    build_rule_projection_nodes,
)




def _event(
    key,
    *,
    receivable_date,
    due_date,
    net=100,
    mapped=50,
    received=20,
    confirmed=True,
    status='partial_invoice',
    risk='warning',
):
    contract_line = SimpleNamespace(pk=f'line-{key}', charge_item=f'charge-{key}')
    return {
        'event_key': key,
        'event_dom_id': f'dom-{key}',
        'is_confirmed': confirmed,
        'contract_line': contract_line,
        'contract_line_url': f'/lines/{key}/',
        'billing_rule': SimpleNamespace(pk=f'rule-{key}'),
        'receivable_date': receivable_date,
        'due_date': due_date,
        'net_amount': Decimal(str(net)),
        'mapped_amount': Decimal(str(mapped)),
        'receipted_amount': Decimal(str(received)),
        'unreceived_amount': Decimal(str(net - received)),
        'collection_status': status,
        'collection_status_label': status,
        'risk_level': risk,
    }






def _rule_line(**overrides):
    values = {
        'pk': 501,
        'valid_from': date(2026, 7, 1),
        'valid_to': None,
        'unit_price': Decimal('100'),
        'quantity': Decimal('1'),
        'charge_item': '规则收费项',
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _billing_rule(rule_type='recurring', **overrides):
    values = {
        'pk': 601,
        'contract_line_id': 501,
        'rule_type': rule_type,
        'billing_cycle': 'month' if rule_type == 'recurring' else '',
        'billing_direction': 'prepay' if rule_type == 'recurring' else '',
        'bill_generation_day': 20 if rule_type == 'recurring' else None,
        'proration_rule': 'none',
        'rounding_precision': '2',


        'amount_method': 'fixed', 'fixed_amount': Decimal('100'),
        'is_active': True,
        'status': 'effective',
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class RevenueRuleProjectionTests(TestCase):
    def test_recurring_projection_obeys_validity_proration_precision_and_generation_day(self):
        line = _rule_line(valid_from=date(2026, 7, 15), valid_to=date(2026, 8, 14))
        rule = _billing_rule(proration_rule='actual_days')

        nodes = build_rule_projection_nodes([line], [rule], today=date(2026, 7, 1), projection_end=date(2026, 8, 31))

        self.assertEqual([node['billing_period'] for node in nodes], ['2026-07', '2026-08'])
        self.assertEqual([node['timeline_date'] for node in nodes], [date(2026, 7, 20), date(2026, 8, 20)])
        self.assertEqual([node['current_plan_amount'] for node in nodes], [Decimal('54.84'), Decimal('45.16')])

    def test_quarterly_postpay_projects_on_clamped_last_month_generation_day(self):
        line = _rule_line(valid_from=date(2026, 1, 1), valid_to=date(2026, 12, 31))
        rule = _billing_rule(billing_cycle='quarter', billing_direction='postpay', bill_generation_day=31)

        nodes = build_rule_projection_nodes([line], [rule], today=date(2026, 1, 1), projection_end=date(2026, 6, 30))

        self.assertEqual([node['billing_period'] for node in nodes], ['2026-01', '2026-04'])
        self.assertEqual([node['timeline_date'] for node in nodes], [date(2026, 3, 31), date(2026, 6, 30)])

    def test_confirmed_recurring_fact_suppresses_only_same_rule_and_period(self):
        line = _rule_line()
        rule = _billing_rule()
        event = {
            'is_confirmed': True,
            'billing_rule': rule,
            'billing_period': '2026-07',
        }

        nodes = build_rule_projection_nodes(
            [line], [rule], [event], today=date(2026, 7, 1), projection_end=date(2026, 8, 31)
        )

        self.assertEqual([node['billing_period'] for node in nodes], ['2026-08'])

    def test_stage_rule_waits_for_date_then_projects_without_confirmation(self):
        line = _rule_line()
        rule = _billing_rule('milestone')
        pending = build_rule_projection_nodes([line], [rule], today=date(2026, 7, 1))
        self.assertEqual(pending[0]['date_certainty'], 'pending_date')
        self.assertEqual(pending[0]['status_label'], '待补日期')
        rule.receivable_date = date(2026, 7, 13)
        scheduled = build_rule_projection_nodes([line], [rule], today=date(2026, 7, 1))
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0]['timeline_date'], date(2026, 7, 13))
        self.assertEqual(scheduled[0]['current_plan_amount'], Decimal('100'))

    def test_stage_date_outside_validity_displays_blocked_plan(self):
        line = _rule_line(valid_to=date(2026, 7, 31))
        rule = _billing_rule('one_time', receivable_date=date(2026, 8, 1))
        node = build_rule_projection_nodes([line], [rule], today=date(2026, 7, 1))[0]
        self.assertEqual(node['status'], 'receivable_outside_validity')
        self.assertEqual(node['timeline_date'], date(2026, 8, 1))

    def test_formed_stage_fact_wins_and_timeline_merges_rule_projection_without_plan(self):
        line = _rule_line()
        rule = _billing_rule('milestone')
        event = _event('stage-formed', receivable_date=date(2026, 7, 10), due_date=date(2026, 7, 20))
        event['billing_rule'] = rule
        event['billing_period'] = '2026-07'

        result = build_revenue_timeline(
            [event],
            today=date(2026, 7, 1),
            contract_lines=[line],
            billing_rules=[rule],

            projection_end=date(2026, 8, 31),
        )

        self.assertEqual([node['kind'] for node in result['all_nodes']], ['formed'])


class RevenueRuleProjectionIntegrationTests(TestCase):
    def test_inactive_contract_line_is_not_projected(self):
        line = _rule_line(status='closed')
        nodes = build_rule_projection_nodes(
            [line], [_billing_rule()], today=date(2026, 7, 1), projection_end=date(2026, 8, 31)
        )
        self.assertEqual(nodes, [])

    def test_stage_node_uses_configured_date_without_trigger_link(self):
        rule = _billing_rule('milestone', receivable_date=date(2026, 7, 12))
        node = build_rule_projection_nodes([_rule_line()], [rule], today=date(2026, 7, 1))[0]
        self.assertEqual(node['timeline_date'], date(2026, 7, 12))



class RevenueRuleProjectionHorizonTests(TestCase):
    def test_default_horizon_projects_across_calendar_year_boundary(self):
        line = _rule_line(valid_from=date(2026, 12, 1))
        rule = _billing_rule(bill_generation_day=20)

        nodes = build_rule_projection_nodes([line], [rule], today=date(2026, 12, 15))

        self.assertIn('2027-01', [node['billing_period'] for node in nodes])
        january = next(node for node in nodes if node['billing_period'] == '2027-01')
        self.assertEqual(january['timeline_date'], date(2027, 1, 20))


class RevenueFactTimelineTests(TestCase):
    def test_financial_facts_and_visible_totals(self):
        today = date(2026, 7, 15)
        rows = [
            _event('overdue', receivable_date=date(2026, 7, 1), due_date=date(2026, 7, 10),
                   net=120, mapped=80, received=30),
            _event('future', receivable_date=today, due_date=date(2026, 8, 1)),
            _event('draft', receivable_date=today, due_date=today, confirmed=False),
        ]
        result = build_revenue_timeline(rows, today=today, filter_key='overdue')
        self.assertEqual([n['event_key'] for n in result['nodes']], ['overdue'])
        self.assertEqual(result['totals']['formed_count'], 2)
        self.assertEqual(result['visible_totals']['receivable_amount'], Decimal('120'))
        self.assertEqual(result['visible_totals']['unreceived_amount'], Decimal('90'))
        self.assertEqual(result['nodes'][0]['invoiced_amount'], Decimal('80'))

    def test_attention_excludes_settled_and_distant_receivables(self):
        today = date(2026, 7, 15)
        rows = [
            _event('settled', receivable_date=today, due_date=date(2026, 7, 1), received=100),
            _event('soon', receivable_date=today, due_date=date(2026, 8, 14)),
            _event('later', receivable_date=today, due_date=date(2026, 8, 15)),
        ]
        result = build_revenue_timeline(rows, today=today, filter_key='attention')
        self.assertEqual([n['event_key'] for n in result['nodes']], ['soon'])

    def test_unknown_filter_is_rejected(self):
        with self.assertRaises(ValueError):
            build_revenue_timeline([], filter_key='invalid')
