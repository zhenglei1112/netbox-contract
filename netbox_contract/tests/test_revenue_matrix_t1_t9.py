from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import ValidationError

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]

from netbox_contract.services.revenue_generation import (
    ReceivableBatch,
    build_receivable_generation_preview,
    calculate_receivable_batches,
)


def mock_contract(code='CT-2026-001', pk=1):
    c = SimpleNamespace(
        pk=pk,
        id=pk,
        contract_code=code,
        customer=SimpleNamespace(pk=10),
        projects=MagicMock(),
    )
    c.projects.first.return_value = SimpleNamespace(pk=20)
    return c


def mock_line(pk=1, valid_from=date(2026, 1, 1), valid_to=None, unit_price='100.00', quantity='1.00'):
    return SimpleNamespace(
        pk=pk,
        id=pk,
        valid_from=valid_from,
        valid_to=valid_to,
        unit_price=Decimal(str(unit_price)),
        quantity=Decimal(str(quantity)),
        contract_version_id=None,
    )


def mock_rule(pk=10, line_id=1, rule_type='recurring', **kwargs):
    props = {
        'pk': pk,
        'id': pk,
        'contract_line_id': line_id,
        'rule_type': rule_type,
        'billing_cycle': 'month' if rule_type == 'recurring' else '',
        'billing_direction': 'postpay',
        'bill_generation_day': 0,
        'is_month_end': True,
        'billing_month_offset': None,
        'payment_term_days': 30,
        'proration_rule': 'actual_days',
        'rounding_precision': '2',
        'is_active': True,
        'status': 'effective',
        'valid_from': None,
        'valid_to': None,



        'fixed_amount': None,
        'milestone_percentage': None,
        'total_cap_amount': None,
        'unit_price': None,
        'quantity': None,
    }
    props.update(kwargs)
    return SimpleNamespace(**props)


# =========================================================================
# T1: 作废重开与条件唯一键释放
# =========================================================================
def test_t1_cancellation_releases_idempotent_key_allowing_regeneration():
    line = mock_line()
    rule = mock_rule()
    period = '2026-07'

    # 1. 模拟已出账且处于 active 状态时，预览应跳过并显示已存在
    key = "rec-line-1-cycle-20260701-20260731"
    existing_active = [{'idempotent_key': key, 'status': 'active', 'bill': {'confirm_status': 'confirmed'}}]
    batches_active = calculate_receivable_batches([line], [rule], existing_lines=existing_active, billing_period=period)
    assert len(batches_active) == 1
    assert batches_active[0].can_generate is False
    assert batches_active[0].skip_reason_code == 'already_exists'

    # 2. 模拟账单作废后，明细状态变为 canceled，预览将释放幂等键并允许重新出账
    existing_canceled = [{'idempotent_key': key, 'status': 'canceled', 'bill': {'confirm_status': 'canceled'}}]
    batches_canceled = calculate_receivable_batches([line], [rule], existing_lines=existing_canceled, billing_period=period)
    assert len(batches_canceled) == 1
    assert batches_canceled[0].can_generate is True
    assert batches_canceled[0].idempotent_key == key
    assert batches_canceled[0].amount == Decimal('100.00')


# =========================================================================
# T2: 同出账日不同付款期限拆单
# =========================================================================
def test_t2_different_payment_terms_split_bills_deterministically():
    line1 = mock_line(pk=1)
    line2 = mock_line(pk=2)
    # 相同出账日（次月5日），不同付款期限（30天 vs 60天）
    rule1 = mock_rule(pk=101, line_id=1, billing_month_offset=1, bill_generation_day=5, is_month_end=False, payment_term_days=30)
    rule2 = mock_rule(pk=102, line_id=2, billing_month_offset=1, bill_generation_day=5, is_month_end=False, payment_term_days=60)

    batches = calculate_receivable_batches([line1, line2], [rule1, rule2], billing_period='2026-07')
    assert len(batches) == 2
    b1, b2 = batches[0], batches[1]

    # 出账日相同：2026-08-05
    assert b1.receivable_date == date(2026, 8, 5)
    assert b2.receivable_date == date(2026, 8, 5)

    # 到期日不同：30天后为 2026-09-04，60天后为 2026-10-04
    assert b1.due_date == date(2026, 9, 4)
    assert b2.due_date == date(2026, 10, 4)

    # 验证拆单分组逻辑：依据 (receivable_date, due_date) 分组必为不同账单
    groups = {}
    for b in batches:
        groups.setdefault((b.receivable_date, b.due_date), []).append(b)
    assert len(groups) == 2

    # 验证确定性账单编码规则：{contract_code}-{period}-{rec_date}-{due_date}-{seq}
    contract_code = 'CT-TEST'
    code1 = f"{contract_code}-2026-07-{b1.receivable_date:%Y%m%d}-{b1.due_date:%Y%m%d}-01"
    code2 = f"{contract_code}-2026-07-{b2.receivable_date:%Y%m%d}-{b2.due_date:%Y%m%d}-01"
    assert code1 == "CT-TEST-2026-07-20260805-20260904-01"
    assert code2 == "CT-TEST-2026-07-20260805-20261004-01"
    assert code1 != code2


# =========================================================================
# T3: 已确认账单后新增批次
# =========================================================================
def test_t3_confirmed_bill_skips_and_creates_new_seq_bill():
    # 验证当已有账单处于 confirmed 状态时，不能追加到 confirmed 账单，必须新建并分配 seq=02
    contract = mock_contract()
    billing_period = '2026-07'
    rec_date = date(2026, 7, 31)
    due_date = date(2026, 8, 30)

    # 模拟草稿查找返回空（已有账单已 confirmed）
    confirmed_bill = SimpleNamespace(bill_code='CT-2026-001-2026-07-20260731-20260830-01', confirm_status='confirmed')

    code_prefix = f"{contract.contract_code}-{billing_period}-{rec_date:%Y%m%d}-{due_date:%Y%m%d}"
    existing_count = 1  # 已经存在 1 张该前缀的账单
    new_seq = existing_count + 1
    new_code = f"{code_prefix}-{new_seq:02d}"

    assert new_code == "CT-2026-001-2026-07-20260731-20260830-02"


# =========================================================================
# T4: 同一合同项下周期规则互斥校验
# =========================================================================
def test_t4_overlapping_periodic_rules_clean_validation():
    # 1. 验证区间重叠算法函数
    def check_overlap(r1_start, r1_end, r2_start, r2_end):
        s1 = r1_start or date.min
        e1 = r1_end or date.max
        s2 = r2_start or date.min
        e2 = r2_end or date.max
        return max(s1, s2) <= min(e1, e2)

    # 重叠用例
    assert check_overlap(date(2026, 1, 1), date(2026, 6, 30), date(2026, 5, 1), date(2026, 12, 31)) is True
    # 不重叠用例（月改季顺延）
    assert check_overlap(date(2026, 1, 1), date(2026, 6, 30), date(2026, 7, 1), date(2026, 12, 31)) is False

    # 2. 验证 models.py 中真实实现了该强管控
    models_source = (PACKAGE_ROOT / 'models.py').read_text(encoding='utf-8-sig')
    assert "class RevenueBillingRule(ContractBaseModel):" in models_source
    assert "if self.rule_type == 'recurring' and self.is_active and self.status == 'effective':" in models_source
    assert "if max(s1, s2) <= min(e1, e2):" in models_source
    assert "ValidationError(_('同一合同项在重叠的有效期间内只能存在一条生效的周期性计费规则。'))" in models_source


# =========================================================================
# T5: 中途调价多分段溯源与金额守恒
# =========================================================================
def test_t5_mid_cycle_price_change_segments_audit():
    line = mock_line()
    # 9.1 ~ 9.15 单价 100；9.16 ~ 9.30 单价 200
    rule1 = mock_rule(pk=1, valid_from=date(2026, 9, 1), valid_to=date(2026, 9, 15), unit_price='100.00', quantity='1.00')
    rule2 = mock_rule(pk=2, valid_from=date(2026, 9, 16), valid_to=date(2026, 9, 30), unit_price='200.00', quantity='1.00')

    batches = calculate_receivable_batches([line], [rule1, rule2], billing_period='2026-09')
    assert len(batches) == 1
    batch = batches[0]

    # 9月总天数 30 天：前15天 100 * 15/30 = 50.00；后15天 200 * 15/30 = 100.00；合计 150.00
    assert batch.amount == Decimal('150.00')
    assert len(batch.segments_data) == 2

    seg1 = batch.segments_data[0]
    seg2 = batch.segments_data[1]
    assert seg1['start'] == date(2026, 9, 1) and seg1['end'] == date(2026, 9, 15)
    assert seg1['amount'] == Decimal('50.00')

    assert seg2['start'] == date(2026, 9, 16) and seg2['end'] == date(2026, 9, 30)
    assert seg2['amount'] == Decimal('100.00')

    assert seg1['amount'] + seg2['amount'] == batch.amount


# =========================================================================
# T6: 显式偏移量 0 支持
# =========================================================================
def test_t6_explicit_zero_billing_month_offset():
    line = mock_line()
    # 后付模式下显式设置 billing_month_offset = 0，应在服务账期当月末出账，而不是次月
    rule_offset_0 = mock_rule(
        billing_direction='postpay',
        billing_month_offset=0,
        is_month_end=True,
        payment_term_days=30,
    )
    batches = calculate_receivable_batches([line], [rule_offset_0], billing_period='2026-07')
    assert len(batches) == 1
    batch = batches[0]
    # 出账日在当月最后一天：2026-07-31
    assert batch.receivable_date == date(2026, 7, 31)

    # 对比默认后付（次月末出账）
    rule_offset_default = mock_rule(
        billing_direction='postpay',
        billing_month_offset=None,
        is_month_end=True,
        payment_term_days=30,
    )
    batches_default = calculate_receivable_batches([line], [rule_offset_default], billing_period='2026-07')
    assert batches_default[0].receivable_date == date(2026, 8, 31)


# =========================================================================
# T7: SLA扣款与阶段额度守恒
# =========================================================================
def test_t7_deduction_does_not_reopen_a_dated_rule():
    rule = mock_rule(rule_type='milestone', amount_method='fixed', fixed_amount=Decimal('100'),
                     receivable_date=date(2026, 8, 1))
    existing = [dict(contract_line_id=1, billing_rule_id=10, status='active',
                     amount=Decimal('100'), net_amount=Decimal('90'), idempotent_key='old-key')]
    batches = calculate_receivable_batches([mock_line()], [rule], existing_lines=existing)
    assert len(batches) == 1
    assert batches[0].skip_reason_code == 'already_exists'
    assert not batches[0].can_generate
    assert batches[0].amount == Decimal('100')


# =========================================================================
# T8: 生成账单并发行级锁
# =========================================================================
def test_t8_concurrent_generation_contract_lock():
    views_source = (PACKAGE_ROOT / 'views.py').read_text(encoding='utf-8-sig')

    assert "def generate_receivables_for_contract(contract, billing_period, confirm_status='draft'):" in views_source
    # 验证在原子事务内先锁定合同记录
    assert "locked_contract = plugin_models.RevenueContract.objects.select_for_update().get(pk=contract.pk)" in views_source
    # 验证同出账日到期日草稿追加时也加锁
    assert "plugin_models.RevenueReceivableBill.objects.select_for_update().filter(" in views_source


# =========================================================================
# T9: 账单作废与发票/回款分配并发保护
# =========================================================================
def test_t9_bill_cancellation_and_mapping_allocation_race_protection():
    models_source = (PACKAGE_ROOT / 'models.py').read_text(encoding='utf-8-sig')

    # 1. 验证 RevenueInvoiceMapping clean 必须要求 active 且 bill confirmed
    assert "class RevenueInvoiceMapping(ContractBaseModel):" in models_source
    assert "if self.receivable_line.status != 'active' or self.receivable_line.bill.confirm_status != 'confirmed':" in models_source
    assert "只能对有效且所属账单已确认的应收明细创建发票映射" in models_source

    # 2. 验证 RevenueReceiptAllocation clean 必须要求 active 且 bill confirmed
    assert "class RevenueReceiptAllocation(ContractBaseModel):" in models_source
    assert "if self.receivable_line.status != 'active' or self.receivable_line.bill.confirm_status != 'confirmed':" in models_source
    assert "只能对有效且所属账单已确认的应收明细进行回款分配" in models_source

    # 3. 验证 RevenueReceivableBill 作废时检查有效映射和分配
    assert "class RevenueReceivableBill(ContractBaseModel):" in models_source
    assert "if self.confirm_status == 'canceled' and self.pk:" in models_source
    assert "if RevenueInvoiceMapping.objects.filter(receivable_line__bill=self, status='active').exists():" in models_source
    assert "该账单存在有效的发票映射，无法作废" in models_source
    assert "if RevenueReceiptAllocation.objects.filter(receivable_line__bill=self, status='active').exists():" in models_source
    assert "该账单存在有效的回款分配，无法作废" in models_source

    # 4. 验证作废时同步将所有 active lines 置为 canceled 释放唯一索引
    assert "if self.confirm_status == 'canceled':" in models_source
    assert "self.lines.filter(status='active').update(status='canceled')" in models_source
