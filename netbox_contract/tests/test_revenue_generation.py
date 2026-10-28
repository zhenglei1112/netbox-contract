from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from netbox_contract.services.revenue_generation import (
    build_receivable_generation_preview,
)


def line(**overrides):
    values = {
        'pk': 1,
        'valid_from': date(2026, 1, 1),
        'valid_to': None,
        'unit_price': Decimal('100.00'),
        'quantity': Decimal('2.00'),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def rule(rule_type='recurring', **overrides):
    values = {
        'pk': 10,
        'contract_line_id': 1,
        'rule_type': rule_type,

        'billing_cycle': 'month' if rule_type == 'recurring' else '',
        'proration_rule': 'none',
        'rounding_precision': '2',
        'is_active': True,
        'status': 'effective',

    }
    values.update(overrides)
    return SimpleNamespace(**values)


def preview(billing_rule, *, existing=(), billing_period='2026-02'):
    return build_receivable_generation_preview(
        [line()],
        [billing_rule],
        billing_period,
        existing_idempotent_keys=existing,
    )


def test_recurring_rule_is_ready_without_plan():
    result = preview(rule())
    row = result['rows'][0]
    assert row['will_create'] is True
    assert row['active_start'] == date(2026, 2, 1)
    assert row['active_end'] == date(2026, 2, 28)
    assert row['amount'] == Decimal('200.00')
    assert result['create_total'] == Decimal('200.00')


def test_stage_missing_date_is_blocked():
    row = preview(rule('milestone', amount_method='fixed', fixed_amount=Decimal('200')))['rows'][0]
    assert not row['will_create']
    assert row['reason_code'] == 'missing_receivable_date'
    assert row['receivable_date'] is None


def test_both_stage_types_use_configured_date():
    for kind in ('milestone', 'one_time'):
        row = preview(rule(kind, amount_method='fixed', fixed_amount=Decimal('200'),
                           receivable_date=date(2026, 2, 12)))['rows'][0]
        assert row['will_create']
        assert row['active_start'] == row['active_end'] == date(2026, 2, 12)
        assert row['amount'] == Decimal('200')
        assert row['idempotent_key'] == 'stage-line-1-rule-10-dated'


def test_stage_month_filter_uses_receivable_date():
    row = preview(rule('milestone', receivable_date=date(2026, 1, 31),
                       amount_method='fixed', fixed_amount=Decimal('200')))['rows'][0]
    assert row['reason_code'] == 'receivable_outside_period'
    assert row['active_start'] is None


def test_stage_duplicate_previews_are_idempotent():
    billing_rule = rule('milestone', receivable_date=date(2026, 2, 12),
                        amount_method='fixed', fixed_amount=Decimal('200'))
    first = preview(billing_rule)['rows'][0]
    second = preview(billing_rule, existing=[first['idempotent_key']])['rows'][0]
    assert first['will_create']
    assert not second['will_create']
    assert second['reason_code'] == 'already_exists'


def test_stage_date_outside_contract_line_validity_cannot_generate():
    result = build_receivable_generation_preview(
        [line(valid_to=date(2026, 2, 10))],
        [rule('milestone', receivable_date=date(2026, 2, 12), amount_method='fixed', fixed_amount=Decimal('200'))],
        '2026-02',
    )
    assert result['rows'][0]['reason_code'] == 'receivable_outside_validity'


def test_invalid_billing_period_is_rejected():
    import pytest

    with pytest.raises(ValueError, match='YYYY-MM'):
        preview(rule(), billing_period='2026-13')
