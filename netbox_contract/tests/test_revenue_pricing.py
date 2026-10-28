from datetime import date
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from netbox_contract.services.revenue_generation import calculate_receivable_batches
from netbox_contract.services.revenue_pricing import line_amount, validate_pricing, validate_rule


D = Decimal
TODAY = date(2026, 12, 31)


def line(**kwargs):
    return NS(
        **{
            'pk': 1,
            'pricing_mode': 'fixed',
            'agreed_amount': D('1000000'),
            'unit_price': None,
            'quantity': None,
            'unit': '',
            'valid_from': date(2026, 1, 1),
            'valid_to': date(2026, 6, 30),
            **kwargs,
        }
    )


def rule(pk=1, method='percentage', **kwargs):
    return NS(
        **{
            'pk': pk,
            'contract_line_id': 1,
            'rule_type': 'milestone',
            'amount_method': method,
            'receivable_date': date(2026, pk, 10),
            
            
            'is_active': True,
            'status': 'effective',
            
            'milestone_percentage': D('20') if method == 'percentage' else None,
            'fixed_amount': D('200000') if method == 'fixed' else None,
            'total_cap_amount': None,
            'unit_price': None,
            'quantity': None,
            
            'payment_term_days': 30,
            **kwargs,
        }
    )




def billed(amount, *, status='confirmed', **kwargs):
    return NS(
        **{
            'contract_line_id': 1,
            'billing_rule_id': 1,
            'status': 'active',
            'bill': NS(confirm_status=status),
            'amount': D(amount),
            'net_amount': D(amount),
            'idempotent_key': 'stage-line-1-rule-1-dated',
            **kwargs,
        }
    )


def batches(rules, existing=(), **kwargs):
    return calculate_receivable_batches(
        [line()], rules, existing_lines=existing, today=TODAY, **kwargs
    )




def test_pricing_modes_and_half_up_rounding():
    assert not validate_pricing(line())
    assert line_amount(line()) == D('1000000.00')
    assert validate_pricing(line(unit_price=D('0')))['unit_price']
    assert validate_pricing(line(agreed_amount=D('0')))['agreed_amount']
    unit = line(pricing_mode='unit', agreed_amount=None, unit_price=D('0.01'), quantity=D('0.5'), unit='米')
    assert not validate_pricing(unit)
    assert line_amount(unit) == D('0.01')
    assert validate_pricing(line(pricing_mode='unit', agreed_amount=None))


@pytest.mark.parametrize('kind', ['milestone', 'one_time'])
@pytest.mark.parametrize('today,ready', [(date(2026, 1, 9), False), (date(2026, 1, 10), True),
                                      (date(2026, 1, 11), True)])
def test_date_boundary(kind, today, ready):
    rows = calculate_receivable_batches([line()], [rule(rule_type=kind)], today=today)
    assert len(rows) == 1
    assert rows[0].can_generate is ready
    assert rows[0].receivable_date == date(2026, 1, 10)


def test_multiple_dates_are_independent_amounts_not_cumulative_targets():
    rules = [rule(milestone_percentage=D('20')), rule(2, milestone_percentage=D('50')),
             rule(3, 'fixed', fixed_amount=D('300000'))]
    rows = batches(rules)
    assert [r.amount for r in rows] == [D('200000'), D('500000'), D('300000')]
    assert all(r.can_generate for r in rows)
    february = batches(rules, billing_period='2026-02')
    assert [r.amount for r in february if r.can_generate] == [D('500000')]


@pytest.mark.parametrize('status', ['draft', 'confirmed'])
def test_existing_rule_relation_suppresses_old_keys_even_after_date_change(status):
    previous = billed('200000', status=status, receivable_date=date(2026, 1, 10),
                      due_date=date(2026, 2, 9))
    rows = batches([rule(receivable_date=date(2026, 2, 10))], [previous])
    assert rows[0].skip_reason_code == 'already_exists'
    assert rows[0].receivable_date == date(2026, 1, 10)


def test_sla_deduction_does_not_create_a_residual_charge_and_canceled_bill_can_reopen():
    previous = billed('200000', net_amount=D('180000'))
    assert len(batches([rule()], [previous])) == 1
    assert batches([rule()], [previous])[0].skip_reason_code == 'already_exists'
    previous.bill.confirm_status = 'canceled'
    assert batches([rule()], [previous])[0].can_generate


def test_over_cap_blocks_all_new_stages_without_truncation():
    rows = batches([rule(), rule(2, 'fixed', fixed_amount=D('900000'))])
    assert [r.amount for r in rows] == [D('200000'), D('900000')]
    assert all(r.skip_reason_code == 'stage_cap_exceeded' for r in rows)


@pytest.mark.parametrize('method', ['per_event', 'cumulative_amount', 'cumulative_percentage', 'legacy'])
def test_removed_stage_algorithms_are_rejected(method):
    assert 'amount_method' in validate_rule(rule(method=method), line())
    assert batches([rule(method=method)])[0].can_generate is False


@pytest.mark.parametrize('extra', [{'is_active': False}, {'status': 'draft'}])
def test_inactive_and_unapproved_stages_are_excluded(extra):
    assert batches([rule(**extra)]) == []


def test_zero_payment_terms_and_range_across_year_boundary():
    r = rule(receivable_date=date(2027, 1, 1), payment_term_days=0)
    rows = calculate_receivable_batches([line(valid_to=None)], [r], today=date(2027, 1, 1),
                                       receivable_start=date(2026, 12, 31), receivable_end=date(2027, 1, 1))
    assert rows[0].can_generate
    assert rows[0].due_date == date(2027, 1, 1)
    assert calculate_receivable_batches([line(valid_to=None)], [r], today=date(2027, 1, 1),
                                       receivable_start=date(2026, 1, 1), receivable_end=date(2026, 12, 31)) == []


def test_invalid_field_combinations_and_positive_amount():
    assert validate_rule(rule(method='fixed', milestone_percentage=D('20')), line())
    assert validate_rule(rule(rule_type='recurring'), line())
    assert validate_rule(rule(method='fixed', fixed_amount=D('0')), line())
    assert validate_rule(rule(milestone_percentage=D('101')), line())


def test_lines_have_independent_caps():
    other = line(pk=2, agreed_amount=D('100'))
    rows = calculate_receivable_batches([line(), other],
        [rule(), rule(2, 'fixed', contract_line_id=2, fixed_amount=D('100'))], today=TODAY)
    assert all(r.can_generate for r in rows)
    assert [r.amount for r in rows] == [D('200000'), D('100')]


def test_production_orm_forms_and_api_validation():
    from pathlib import Path
    import subprocess
    import sys

    script = Path(__file__).resolve().parents[2] / 'testing/check_engineering_pricing.py'
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_removed_trigger_schema_migration_on_empty_database():
    from pathlib import Path
    import subprocess
    import sys

    script = Path(__file__).resolve().parents[2] / 'testing/check_engineering_pricing.py'
    result = subprocess.run([sys.executable, str(script), '--migration'], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_pricing_form_javascript():
    from pathlib import Path
    import shutil
    import subprocess

    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js is required for browser-policy checks')
    script = Path(__file__).resolve().parents[2] / 'testing/check_revenue_pricing_form.js'
    result = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr



def test_date_schema_migration_without_data_conversion():
    from pathlib import Path
    import subprocess
    import sys
    script = Path(__file__).resolve().parents[2] / 'testing/check_engineering_pricing.py'
    result = subprocess.run([sys.executable, str(script), '--date-migration'], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_only_current_pricing_modes_are_accepted():
    assert validate_pricing(line(pricing_mode='legacy'))
    current = line(pricing_mode='unit', agreed_amount=None, unit_price=D('100'), quantity=D('2'), unit='月')
    assert not validate_pricing(current)
    assert not validate_rule(rule(method='recurring', rule_type='recurring', milestone_percentage=None), current)
    assert validate_rule(rule(method='legacy', rule_type='recurring'), current)


def test_sla_schema_removes_adjustments_and_enforces_amounts():
    from pathlib import Path
    import subprocess
    import sys
    script = Path(__file__).resolve().parents[2] / 'testing/check_sla_schema.py'
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
