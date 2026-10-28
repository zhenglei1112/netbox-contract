from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from pathlib import Path
import subprocess
import sys

from netbox_contract.services.revenue_generation_calendar import (
    build_generation_calendar, generation_fingerprint, select_generation_range,
)


def contract_line(**values):
    return SimpleNamespace(**{
        'pk': 1, 'valid_from': date(2025, 1, 1), 'valid_to': None,
        'unit_price': Decimal('100'), 'quantity': Decimal('1'), **values,
    })


def billing_rule(**values):
    return SimpleNamespace(**{
        'pk': 1, 'contract_line_id': 1, 'rule_type': 'recurring', 'billing_cycle': 'month',
        'billing_direction': 'postpay', 'bill_generation_day': 15, 'billing_month_offset': None,
        'proration_rule': 'none', 'rounding_precision': '2', 'is_active': True, 'status': 'effective',
           **values,
    })


def calendar(rule=None, *, lines=None, existing=(), year=2026, today=date(2026, 12, 31)):
    return build_generation_calendar(
        lines or [contract_line()], [rule or billing_rule()], existing, year, today=today,
    )


def selected(data, first=1, last=12):
    from calendar import monthrange
    year = data['year']
    return select_generation_range(data, date(year, first, 1), date(year, last, monthrange(year, last)[1]))


def test_postpaid_quarter_is_in_april_once_and_not_march():
    data = calendar(billing_rule(billing_cycle='quarter'))
    assert [row['receivable_date'] for row in data['rows']] == [
        date(2026, month, 15) for month in (1, 4, 7, 10)
    ]
    april = data['months'][3]['rows'][0]
    assert april['period_start'] == date(2026, 1, 1)
    assert april['period_end'] == date(2026, 3, 31)
    assert not data['months'][2]['rows']
    assert selected(data, 4, 6)['create_count'] == 1


def test_postpaid_annual_cycle_scans_previous_year_only_once():
    data = calendar(billing_rule(billing_cycle='year'))
    assert len(data['rows']) == 1
    assert data['rows'][0]['receivable_date'] == date(2026, 1, 15)
    assert data['rows'][0]['period_start'] == date(2025, 1, 1)
    assert data['rows'][0]['period_end'] == date(2025, 12, 31)


def test_offsets_are_inverted_without_a_fixed_lookback_limit():
    for offset in (-14, 0, 26):
        data = calendar(billing_rule(billing_month_offset=offset), lines=[contract_line(valid_from=date(2020, 1, 1))])
        assert len(data['rows']) == 12
        assert {row['receivable_date'].month for row in data['rows']} == set(range(1, 13))


def test_prepay_first_cycle_clamped_to_service_start_is_included():
    data = calendar(
        billing_rule(billing_direction='prepay', billing_month_offset=-1),
        lines=[contract_line(valid_from=date(2026, 4, 20))],
    )
    assert any(row['receivable_date'] == date(2026, 4, 20) for row in data['rows'])
    assert all(row['period_start'] >= date(2026, 4, 1) for row in data['rows'])


def test_prepay_effective_rule_start_is_included_after_a_long_offset():
    data = calendar(billing_rule(
        billing_direction='prepay', billing_month_offset=-6, valid_from=date(2026, 1, 20),
    ))
    assert any(row['receivable_date'] == date(2026, 1, 20) for row in data['rows'])


def test_month_quarter_year_do_not_filter_rule_cycle():
    data = calendar()
    assert selected(data, 4, 4)['create_count'] == 1
    assert selected(data, 4, 6)['create_count'] == 3
    assert selected(data)['create_count'] == 12


def test_generated_uses_persisted_dates_amounts_and_confirmation_status():
    first = calendar()['rows'][0]
    existing = SimpleNamespace(
        status='active', idempotent_key=first['idempotent_key'], amount=Decimal('123'),
        net_amount=Decimal('129'), receivable_date=date(2026, 2, 5), due_date=date(2026, 3, 5),
        start_date=date(2025, 12, 1), end_date=date(2025, 12, 31),
        bill=SimpleNamespace(confirm_status='draft'), contract_line=contract_line(), billing_rule=billing_rule(),
    )
    data = calendar(existing=[existing], today=date(2026, 2, 20))
    assert data['months'][0]['generated_count'] == 0
    february = data['months'][1]
    assert february['generated_count'] == 1
    assert february['generated_amount'] == Decimal('129')
    assert february['draft_count'] == 1
    assert february['ready_count'] == 1
    assert data['months'][2]['pending_count'] == 1
    existing.bill.confirm_status = 'confirmed'
    assert calendar(existing=[existing])['months'][1]['confirmed_count'] == 1


def test_future_does_not_become_generatable_when_selected():
    data = calendar(today=date(2026, 3, 14))
    march = selected(data, 3, 3)
    assert march['create_count'] == 0
    assert march['pending_count'] == 1
    assert march['rows'][0]['reason_code'] == 'not_due'


def test_stage_date_appears_in_its_month_and_missing_date_is_separate():
    rule = billing_rule(rule_type='milestone', receivable_date=date(2026, 3, 2),
                        amount_method='fixed', fixed_amount=Decimal('100'))
    data = calendar(rule)
    assert not data['months'][1]['rows']
    assert data['months'][2]['rows'][0]['receivable_date'] == date(2026, 3, 2)
    rule.receivable_date = None
    assert calendar(rule)['undated'][0]['reason'] == '待补日期'
    assert calendar(rule)['ready_count'] == 0


def test_future_date_has_pending_amount_and_no_generation():
    rule = billing_rule(rule_type='one_time', receivable_date=date(2026, 6, 1),
                        amount_method='fixed', fixed_amount=Decimal('100'))
    data = calendar(rule, today=date(2026, 5, 31))
    assert data['months'][5]['pending_count'] == 1
    assert data['months'][5]['ready_count'] == 0


def test_empty_month_and_inactive_rule_have_no_receivables():
    data = calendar(billing_rule(is_active=False))
    assert all(month['ready_count'] + month['pending_count'] == 0 for month in data['months'])


def test_fingerprint_changes_for_money_dates_and_candidates():
    original = generation_fingerprint(selected(calendar()))
    assert original == generation_fingerprint(selected(calendar()))
    assert original != generation_fingerprint(selected(calendar(billing_rule(unit_price=Decimal('101')))))
    assert original != generation_fingerprint(selected(calendar(billing_rule(bill_generation_day=16))))
    assert original != generation_fingerprint(selected(calendar(), 1, 3))


def test_controller_and_persistence_against_isolated_database():
    script = Path(__file__).resolve().parents[2] / 'testing/check_generation_calendar.py'
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
