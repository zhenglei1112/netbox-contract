"""Rolling service cycles share boundaries across preview, calendar and forecasts."""

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from pathlib import Path
import subprocess
import sys

import pytest

from netbox_contract.services.revenue_generation import (
    _add_months, _rule_cycle_bounds, build_receivable_generation_preview,
    calculate_receivable_batches,
)
from netbox_contract.services.revenue_generation_calendar import (
    build_generation_calendar, generation_fingerprint, select_generation_range,
)
from netbox_contract.services.revenue_timeline import build_rule_projection_nodes
from netbox_contract.services.revenue_views import _anniversary_plan


def line(**values):
    return SimpleNamespace(**{
        'pk': 1, 'valid_from': date(2026, 1, 15), 'valid_to': None,
        'unit_price': Decimal('310'), 'quantity': Decimal('1'), 'status': 'active',
        **values,
    })


def rule(**values):
    return SimpleNamespace(**{
        'pk': 10, 'contract_line_id': 1, 'rule_type': 'recurring',
        'billing_cycle': 'month', 'billing_cycle_mode': 'anniversary',
        'billing_direction': 'postpay', 'bill_generation_day': 15,
        'billing_month_offset': None, 'proration_rule': 'actual_days',
        'rounding_precision': '2', 'status': 'effective', 'is_active': True,
        **values,
    })


def batches(*, contract_line=None, rules=None, **values):
    return calculate_receivable_batches(
        [contract_line or line()], rules or [rule()], today=date(2030, 12, 31), **values,
    )


@pytest.mark.parametrize('day', [15, 29, 30, 31])
@pytest.mark.parametrize('cycle,interval', [('month', 1), ('quarter', 3), ('year', 12)])
def test_cycles_are_contiguous_and_always_recomputed_from_original_anchor(day, cycle, interval):
    anchor = date(2024, 1, day)
    service = line(valid_from=anchor)
    billing = rule(billing_cycle=cycle)
    for index in range(18):
        start = _add_months(anchor, index * interval)
        next_start = _add_months(anchor, (index + 1) * interval)
        assert _rule_cycle_bounds(start, billing, service) == (
            start, next_start - timedelta(days=1), f'{start:%Y-%m}',
        )
        assert _rule_cycle_bounds(next_start - timedelta(days=1), billing, service)[0] == start


def test_leap_day_returns_after_non_leap_years():
    service = line(valid_from=date(2024, 2, 29))
    billing = rule(billing_cycle='year')
    assert _rule_cycle_bounds(date(2027, 3, 1), billing, service)[:2] == (
        date(2027, 2, 28), date(2028, 2, 28),
    )
    assert _rule_cycle_bounds(date(2028, 2, 29), billing, service)[0] == date(2028, 2, 29)


def test_rule_start_has_priority_and_new_version_resets_anchor():
    old = rule(valid_to=date(2026, 4, 19))
    new = rule(pk=11, valid_from=date(2026, 4, 20), unit_price=Decimal('620'))
    result = batches(rules=[old, new], scan_end=date(2026, 5, 21))
    assert [(b.service_start, b.service_end) for b in result][-3:] == [
        (date(2026, 4, 15), date(2026, 4, 19)),
        (date(2026, 4, 20), date(2026, 5, 19)),
        (date(2026, 5, 20), date(2026, 6, 19)),
    ]
    assert result[-2].amount == Decimal('620')
    assert result[-2].billing_rule_ids == (11,)
    assert result[-2].calculation_basis['cycle_anchor'] == '2026-04-20'


def test_mode_and_interval_change_does_not_charge_rules_in_each_others_cycles():
    old = rule(billing_cycle_mode='calendar', valid_to=date(2026, 2, 19))
    new = rule(pk=11, valid_from=date(2026, 2, 20), billing_cycle='quarter')
    result = batches(rules=[old, new], scan_end=date(2026, 3, 31))
    assert [(b.service_start, b.service_end, b.billing_rule_ids) for b in result] == [
        (date(2026, 1, 15), date(2026, 1, 31), (10,)),
        (date(2026, 2, 1), date(2026, 2, 19), (10,)),
        (date(2026, 2, 20), date(2026, 5, 19), (11,)),
    ]


@pytest.mark.parametrize('proration,expected', [('actual_days', '160'), ('none', '310'), ('full_month', '310')])
def test_partial_last_cycle_uses_complete_rolling_cycle_denominator(proration, expected):
    result = batches(
        contract_line=line(valid_to=date(2026, 1, 30)),
        rules=[rule(proration_rule=proration)], scan_end=date(2026, 2, 28),
    )
    assert len(result) == 1
    assert result[0].canonical_cycle_end == date(2026, 2, 14)
    assert result[0].amount == Decimal(expected)


def test_rule_before_service_is_clipped_without_moving_anchor():
    result = batches(
        rules=[rule(valid_from=date(2026, 1, 1))], billing_period='2026-01',
    )
    assert result[0].service_start == date(2026, 1, 15)
    assert result[0].amount == Decimal('170')


@pytest.mark.parametrize('cycle', ['month', 'quarter', 'year'])
def test_price_is_for_whole_cycle(cycle):
    result = batches(rules=[rule(billing_cycle=cycle)], billing_period='2026-01')
    assert len(result) == 1
    assert result[0].amount == Decimal('310')
    assert result[0].billing_period == '2026-01'


def test_legacy_selector_requires_cycle_start_in_selected_month():
    assert not batches(rules=[rule(billing_cycle='quarter')], billing_period='2026-02')
    result = batches(rules=[rule(billing_cycle='quarter')], billing_period='2026-04')
    assert result[0].canonical_cycle_start == date(2026, 4, 15)


@pytest.mark.parametrize('direction,offset,month_end,expected', [
    ('prepay', None, False, date(2026, 1, 15)),
    ('postpay', None, False, date(2026, 3, 15)),
    ('postpay', 0, False, date(2026, 2, 15)),
    ('postpay', -1, False, date(2026, 1, 15)),
    ('prepay', 2, False, date(2026, 3, 15)),
    ('postpay', 0, True, date(2026, 2, 28)),
])
def test_billing_dates_keep_existing_configuration(direction, offset, month_end, expected):
    result = batches(rules=[rule(
        billing_direction=direction, billing_month_offset=offset,
        is_month_end=month_end, payment_term_days=10,
    )], billing_period='2026-01')
    assert result[0].receivable_date == expected
    assert result[0].due_date == expected + timedelta(days=10)


@pytest.mark.parametrize('offset', [-14, 0, 26])
@pytest.mark.parametrize('cycle', ['month', 'quarter', 'year'])
def test_calendar_inverts_offsets_and_matches_wide_service_scan(offset, cycle):
    service = line(valid_from=date(2020, 1, 31))
    billing = rule(billing_month_offset=offset, billing_cycle=cycle)
    wide = batches(contract_line=service, rules=[billing], scan_end=date(2029, 12, 31))
    expected = {b.idempotent_key for b in wide if b.receivable_date.year == 2026}
    actual = batches(contract_line=service, rules=[billing],
                     receivable_start=date(2026, 1, 1), receivable_end=date(2026, 12, 31))
    assert {b.idempotent_key for b in actual} == expected
    assert expected


def test_terminated_cycle_is_still_found_in_later_billing_month():
    result = batches(contract_line=line(valid_to=date(2026, 1, 20)),
                     receivable_start=date(2026, 3, 1), receivable_end=date(2026, 3, 31))
    assert len(result) == 1
    assert result[0].service_end == date(2026, 1, 20)


def test_first_prepay_floor_does_not_shift_later_cycles():
    result = batches(rules=[rule(billing_direction='prepay', billing_month_offset=-6)],
                     receivable_start=date(2026, 1, 1), receivable_end=date(2026, 1, 31))
    assert result
    assert all(b.receivable_date == date(2026, 1, 15) for b in result)
    assert any(b.canonical_cycle_start == date(2026, 7, 15) for b in result)


def test_calendar_preview_idempotency_snapshots_and_fingerprint():
    service, billing = line(), rule()
    original = build_receivable_generation_preview([service], [billing], '2026-01')['batches'][0]
    data = build_generation_calendar([service], [billing], [], 2026, today=date(2026, 12, 31))
    march = select_generation_range(data, date(2026, 3, 1), date(2026, 3, 31))
    assert march['rows'][0]['batch'].idempotent_key == original.idempotent_key
    assert march['rows'][0]['amount'] == original.amount
    assert original.segments_data[0]['snapshot']['billing_cycle_mode'] == 'anniversary'
    existing = SimpleNamespace(idempotent_key=original.idempotent_key, status='active')
    repeated = batches(billing_period='2026-01', existing_lines=[existing])[0]
    assert repeated.skip_reason_code == 'already_exists'
    changed = build_generation_calendar([service], [rule(valid_from=date(2026, 1, 16))], [], 2026)
    changed_march = select_generation_range(changed, date(2026, 3, 1), date(2026, 3, 31))
    assert generation_fingerprint(changed_march) != generation_fingerprint(march)


def test_timeline_and_plan_months_share_generation_dates_and_money():
    service, billing = line(valid_to=date(2026, 1, 20)), rule()
    # Projection node presentation needs the same line identity as real views.
    service.get_absolute_url = lambda: '/line/1/'
    billing.get_absolute_url = lambda: '/rule/10/'
    result = build_rule_projection_nodes([service], [billing], today=date(2026, 1, 1),
                                         projection_end=date(2026, 12, 31))
    batch = batches(contract_line=service, billing_period='2026-01')[0]
    assert result[0]['timeline_date'] == batch.receivable_date
    assert result[0]['current_plan_amount'] == batch.amount
    assert _anniversary_plan(service, [billing], 2026) == {3: batch.amount}


def test_timeline_suppresses_exact_generated_cycle_instead_of_whole_billing_month():
    service = line()
    billing = rule(billing_direction='prepay', billing_month_offset=-2)
    result = batches(rules=[billing], receivable_start=date(2026, 1, 1), receivable_end=date(2026, 1, 31))
    assert len(result) == 3
    formed = {'is_confirmed': True, 'billing_rule': billing, 'billing_period': '2026-01',
              'line': SimpleNamespace(idempotent_key=result[0].idempotent_key, canonical_period='2026-01')}
    nodes = build_rule_projection_nodes([service], [billing], [formed], today=date(2026, 1, 1),
                                       projection_end=date(2026, 1, 31))
    assert len(nodes) == 2
    assert {node['billing_period'] for node in nodes} == {'2026-02', '2026-03'}


def test_calendar_mode_still_has_natural_quarters():
    result = batches(rules=[rule(billing_cycle_mode='calendar', billing_cycle='quarter')],
                     billing_period='2026-02')[0]
    assert result.canonical_cycle_start == date(2026, 1, 1)
    assert result.canonical_cycle_end == date(2026, 3, 31)
    assert result.billing_period == '2026-03'


def test_migration_and_production_model_validation_against_isolated_database():
    script = Path(__file__).resolve().parents[2] / 'testing/check_billing_cycle_mode.py'
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
