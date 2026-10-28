"""Unit and logic regression tests for the 8 critical defects identified in revenue billing refactoring.
"""

import ast
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from netbox_contract.services.revenue_generation import (
    ReceivableBatch,
    calculate_receivable_batches,
)

PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def test_defect_1_models_fields_present():
    """Verify RevenueBillingRule and RevenueBillingSegment declare the expected new fields."""
    models_file = PACKAGE_ROOT / 'models.py'
    tree = ast.parse(models_file.read_text(encoding='utf-8'))

    rule_fields = set()
    segment_fields = set()

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            if node.name == 'RevenueBillingRule':
                for item in node.body:
                    if isinstance(item, ast.Assign):
                        for target in item.targets:
                            if isinstance(target, ast.Name):
                                rule_fields.add(target.id)
            elif node.name == 'RevenueBillingSegment':
                for item in node.body:
                    if isinstance(item, ast.Assign):
                        for target in item.targets:
                            if isinstance(target, ast.Name):
                                segment_fields.add(target.id)

    required_rule_fields = {
        'fixed_amount',
        'milestone_percentage',
        'total_cap_amount',
        'unit_price',
        'quantity',
        'valid_from',
        'valid_to',
        'billing_month_offset',
        'is_month_end',
        'payment_term_days',
    }
    for f in required_rule_fields:
        assert f in rule_fields, f"RevenueBillingRule is missing field '{f}'"

    assert 'receivable_line' in segment_fields, "RevenueBillingSegment is missing field 'receivable_line'"


def test_defect_2_receivable_batch_properties():
    """Verify ReceivableBatch has is_future, is_billable, and status properties."""
    batch_past = ReceivableBatch(
        idempotent_key='k1',
        contract_line_id=1,
        contract_line=None,
        billing_rule_ids=(1,),
        rule=None,
        rule_type='recurring',
        service_start=date(2026, 1, 1),
        service_end=date(2026, 1, 31),
        canonical_cycle_start=date(2026, 1, 1),
        canonical_cycle_end=date(2026, 1, 31),
        billing_period='2026-01',
        amount=Decimal('100.00'),
        receivable_date=date(2026, 1, 31),
        due_date=date(2026, 3, 2),
        schedule_state='firm',
        can_generate=True,
        skip_reason_code='',
        skip_reason='',
    )
    assert batch_past.is_future is False
    assert batch_past.is_billable is True
    assert batch_past.status == 'firm'

    batch_future = ReceivableBatch(
        idempotent_key='k2',
        contract_line_id=1,
        contract_line=None,
        billing_rule_ids=(1,),
        rule=None,
        rule_type='recurring',
        service_start=date(2099, 1, 1),
        service_end=date(2099, 1, 31),
        canonical_cycle_start=date(2099, 1, 1),
        canonical_cycle_end=date(2099, 1, 31),
        billing_period='2099-01',
        amount=Decimal('100.00'),
        receivable_date=date(2099, 1, 31),
        due_date=date(2099, 3, 2),
        schedule_state='firm',
        can_generate=False,
        skip_reason_code='not_due',
        skip_reason='未到出账日期',
    )
    assert batch_future.is_future is True
    assert batch_future.is_billable is False

    batch_pending_date = ReceivableBatch(
        idempotent_key='',
        contract_line_id=1,
        contract_line=None,
        billing_rule_ids=(1,),
        rule=None,
        rule_type='milestone',
        service_start=None,
        service_end=None,
        canonical_cycle_start=None,
        canonical_cycle_end=None,
        billing_period='',
        amount=Decimal('500.00'),
        receivable_date=None,
        due_date=None,
        schedule_state='pending_date',
        can_generate=False,
        skip_reason_code='awaiting_trigger',
        skip_reason='',
    )
    assert batch_pending_date.is_future is True
    assert batch_pending_date.is_billable is False
    assert batch_pending_date.status == 'pending_date'


def test_defect_3_preview_receivables_clean_query():
    """Verify preview passes complete receivable objects without deleted plan fields."""
    views_file = PACKAGE_ROOT / 'views.py'
    content = views_file.read_text(encoding='utf-8')

    assert 'plan__contract=contract' not in content
    assert 'plan__billing_rule' not in content
    assert 'existing_lines=existing_lines' in content


def test_defect_4_quarterly_rule_not_billed_monthly():
    """Quarterly rule with price 300 should produce 1 batch of 300 per quarter, not 3 batches totaling 900."""
    line = SimpleNamespace(
        pk=1,
        id=1,
        valid_from=date(2026, 1, 1),
        valid_to=date(2026, 12, 31),
        unit_price=Decimal('300.00'),
        quantity=Decimal('1.00'),
    )
    rule = SimpleNamespace(
        pk=10,
        id=10,
        contract_line_id=1,
        rule_type='recurring',
        billing_cycle='quarter',
        billing_direction='postpay',
        bill_generation_day=31,
        is_month_end=True,
        billing_month_offset=0,
        payment_term_days=30,
        proration_rule='actual_days',
        rounding_precision='2',
        is_active=True,
        status='effective',
        valid_from=None,
        valid_to=None,
        unit_price=Decimal('300.00'),
        quantity=Decimal('1.00'),
    )

    # Scan 6 months (Q1 and Q2)
    batches = calculate_receivable_batches(
        [line],
        [rule],
        today=date(2026, 7, 1),
        scan_start=date(2026, 1, 1),
        scan_end=date(2026, 6, 30),
    )

    # In 6 months, there are 2 quarters -> exactly 2 batches
    assert len(batches) == 2
    b1, b2 = batches[0], batches[1]
    assert b1.amount == Decimal('300.00')
    assert b1.canonical_cycle_start == date(2026, 1, 1)
    assert b1.canonical_cycle_end == date(2026, 3, 31)
    assert b1.billing_period == '2026-03'

    assert b2.amount == Decimal('300.00')
    assert b2.canonical_cycle_start == date(2026, 4, 1)
    assert b2.canonical_cycle_end == date(2026, 6, 30)
    assert b2.billing_period == '2026-06'


def test_defect_5_same_day_distinct_stage_rules():
    """Separate installments on the same date need separate rules, with stable identities."""
    line = SimpleNamespace(pk=1, valid_from=date(2026, 1, 1), valid_to=date(2026, 12, 31),
                           unit_price=Decimal('100'), quantity=Decimal('1'))
    rules = [SimpleNamespace(pk=pk, contract_line_id=1, rule_type='milestone', amount_method='fixed',
                             fixed_amount=Decimal('30'), receivable_date=date(2026, 6, 15),
                             is_active=True, status='effective') for pk in (10, 11)]
    batches = calculate_receivable_batches([line], rules, today=date(2026, 6, 20))
    assert len(batches) == 2
    assert all(b.can_generate and b.amount == Decimal('30') for b in batches)
    assert batches[0].idempotent_key != batches[1].idempotent_key


def test_defect_6_concurrency_lock_protocol():
    """Verify models implement select_for_update in save methods for locking order."""
    models_file = PACKAGE_ROOT / 'models.py'
    content = models_file.read_text(encoding='utf-8')

    # Financial writes serialize on the contract.
    assert "RevenueContract.objects.select_for_update()" in content
    state = (PACKAGE_ROOT / 'services' / 'revenue_pricing_state.py').read_text(encoding='utf-8')
    assert 'RevenueContract.objects.select_for_update()' in state
    # Receivable bill cancellation locks contract and bill lines
    assert "RevenueReceivableLine.objects.select_for_update().filter(bill=locked_bill)" in content
    # Invoice mapping and receipt allocation lock receivable line
    assert "RevenueReceivableLine.objects.select_for_update().select_related('bill').get(pk=self.receivable_line_id)" in content


def test_defect_7_cannot_generate_when_rec_date_in_future_even_with_billing_period():
    """Selecting a future billing_period must NOT bypass 'can_generate=False' when rec_date > today."""
    line = SimpleNamespace(
        pk=1,
        id=1,
        valid_from=date(2026, 1, 1),
        valid_to=date(2026, 12, 31),
        unit_price=Decimal('100.00'),
        quantity=Decimal('1.00'),
    )
    rule = SimpleNamespace(
        pk=10,
        id=10,
        contract_line_id=1,
        rule_type='recurring',
        billing_cycle='month',
        billing_direction='postpay',
        bill_generation_day=5,
        is_month_end=False,
        billing_month_offset=1,  # bills on 5th of next month
        payment_term_days=30,
        proration_rule='full_month',
        rounding_precision='2',
        is_active=True,
        status='effective',
        valid_from=None,
        valid_to=None,
        unit_price=Decimal('100.00'),
        quantity=Decimal('1.00'),
    )

    # Today is 2026-09-24, user selects billing_period='2026-12' -> rec_date is 2027-01-05
    batches = calculate_receivable_batches(
        [line],
        [rule],
        billing_period='2026-12',
        today=date(2026, 9, 24),
    )

    assert len(batches) == 1
    batch = batches[0]
    assert batch.receivable_date == date(2027, 1, 5)
    assert batch.can_generate is False
    assert batch.skip_reason_code == 'not_due'
    assert '未到出账日期' in batch.skip_reason


def test_defect_8_api_views_not_broken():
    """Verify api/views.py has restored ContractViewSet, InvoiceViewSet, ServiceProviderViewSet correctly."""
    api_views_file = PACKAGE_ROOT / 'api' / 'views.py'
    content = api_views_file.read_text(encoding='utf-8')

    assert 'calculated_rc=Round(' in content
    assert 'filterset_class = filtersets.ContractFilterSet' in content
    assert 'filterset_class = filtersets.InvoiceFilterSet' in content
    assert 'filterset_class = filtersets.ServiceProviderFilterSet' in content
    assert "'template'" not in content  # should not prefetch template as relation
    assert "'circuit'" not in content   # should not prefetch circuit
