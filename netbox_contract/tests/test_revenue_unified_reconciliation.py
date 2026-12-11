from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from netbox_contract.services.revenue_events import (
    build_revenue_event_rows,
    build_unified_receivable_rows,
)
from netbox_contract.services.revenue_generation import calculate_receivable_batches


PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def _make_contract_line(pk=1, amount=Decimal('1000.00'), valid_from=date(2026, 1, 1), valid_to=date(2026, 12, 31)):
    project = SimpleNamespace(pk=10)
    project.__str__ = lambda self: '演示项目'
    line = SimpleNamespace(
        pk=pk,
        id=pk,
        project=project,
        revenue_order=None,
        charge_item=f'合同项-{pk}',
        unit_price=amount,
        quantity=Decimal('1'),
        calculated_amount=amount,
        valid_from=valid_from,
        valid_to=valid_to,
        status='active',
    )
    line.__str__ = lambda self: self.charge_item
    return line


def _make_stage_rule(pk, contract_line, *, rec_date, fixed_amount):
    rule = SimpleNamespace(
        pk=pk,
        id=pk,
        contract_line_id=contract_line.pk,
        contract_line=contract_line,
        rule_type='milestone',
        amount_method='fixed',
        fixed_amount=fixed_amount,
        receivable_date=rec_date,
        payment_term_days=30,
        valid_from=contract_line.valid_from,
        valid_to=contract_line.valid_to,
        is_active=True,
        status='effective',
    )
    rule.__str__ = lambda self: f'阶段规则-{pk}'
    return rule


def _make_receivable_line(
    pk,
    contract_line,
    *,
    rule=None,
    idempotent_key='',
    period='2026-01',
    rec_date=date(2026, 1, 15),
    due_date=date(2026, 2, 14),
    amount=Decimal('200.00'),
    sla_deduction=Decimal('0.00'),
    confirm_status='confirmed',
):
    bill = SimpleNamespace(
        pk=100 + pk,
        bill_code=f'BILL-{pk}',
        billing_period=period,
        confirm_status=confirm_status,
        coordination_status='pending',
        expected_pay_date=None,
        coordination_notes='',
        get_confirm_status_display=lambda: '已确认' if confirm_status == 'confirmed' else '草稿',
        get_coordination_status_display=lambda: '待协调/跟进中',
    )
    line = SimpleNamespace(
        pk=pk,
        id=pk,
        bill=bill,
        contract_line=contract_line,
        contract_line_id=contract_line.pk,
        billing_rule=rule,
        billing_rule_id=rule.pk if rule else None,
        idempotent_key=idempotent_key,
        start_date=rec_date,
        end_date=rec_date,
        receivable_date=rec_date,
        due_date=due_date,
        amount=amount,
        sla_deduction=sla_deduction,
        net_amount=amount - sla_deduction,
        status='active',
    )
    return line


def test_unified_rows_full_outer_join_preserves_matched_forecast_and_manual_lines():
    today = date(2026, 5, 1)
    contract_line = _make_contract_line(pk=1, amount=Decimal('1200.00'))

    # 1. 已出账阶段规则（含 SLA 扣款，用于验证以事实 net_amount 为准）
    rule_billed = _make_stage_rule(11, contract_line, rec_date=date(2026, 2, 1), fixed_amount=Decimal('200.00'))
    # 2. 可出账阶段规则（未出账，不应被归为未来预测）
    rule_billable = _make_stage_rule(12, contract_line, rec_date=date(2026, 4, 15), fixed_amount=Decimal('300.00'))
    # 3. 未来阶段规则（未出账，应标记 is_future_forecast=True）
    rule_future = _make_stage_rule(13, contract_line, rec_date=date(2026, 10, 1), fixed_amount=Decimal('400.00'))
    # 4. 待补日期规则（未出账，不应被未来开关隐藏）
    rule_pending = _make_stage_rule(14, contract_line, rec_date=None, fixed_amount=Decimal('100.00'))

    billed_line = _make_receivable_line(
        1,
        contract_line,
        rule=rule_billed,
        idempotent_key='stage-line-1-rule-11-dated',
        period='2026-02',
        rec_date=date(2026, 2, 1),
        due_date=date(2026, 3, 3),
        amount=Decimal('200.00'),
        sla_deduction=Decimal('10.00'),
    )
    # 5. 手工补录/无规则对应的应收明细（右差集）
    manual_line = _make_receivable_line(
        2,
        contract_line,
        rule=None,
        idempotent_key='',
        period='2026-03',
        rec_date=date(2026, 3, 1),
        due_date=date(2026, 3, 31),
        amount=Decimal('50.00'),
    )

    existing_lines = [billed_line, manual_line]
    batches = calculate_receivable_batches(
        [contract_line],
        [rule_billed, rule_billable, rule_future, rule_pending],
        existing_lines=existing_lines,
        today=today,
    )
    batch_by_rule = {b.rule.pk: b for b in batches}
    assert batch_by_rule[11].existing_line_id == 1
    assert batch_by_rule[12].existing_line_id is None
    assert batch_by_rule[13].existing_line_id is None

    chain_rows = build_revenue_event_rows(existing_lines, [], [], today=today)
    unified = build_unified_receivable_rows(chain_rows, batches)

    # 共 5 行：1 交集 + 3 左差集 + 1 右差集
    assert len(unified) == 5
    billed_rows = [r for r in unified if not r['is_forecast']]
    forecast_rows = [r for r in unified if r['is_forecast']]
    assert len(billed_rows) == 2
    assert len(forecast_rows) == 3

    # 交集行保留事实 net_amount (190.00) 并附带 rule 和 batch
    matched = next(r for r in billed_rows if r['line'].pk == 1)
    assert matched['net_amount'] == Decimal('190.00')
    assert matched['rule'].pk == 11
    assert matched['batch'] is batch_by_rule[11]

    # 右差集手工行不丢失
    manual = next(r for r in billed_rows if r['line'].pk == 2)
    assert manual['batch'] is None
    assert manual['net_amount'] == Decimal('50.00')

    # 左差集：仅未来应收标记 is_future_forecast=True
    forecast_by_rule = {r['rule'].pk: r for r in forecast_rows}
    assert forecast_by_rule[12]['is_future_forecast'] is False
    assert forecast_by_rule[12]['collection_status'] == 'forecast:billable'
    assert forecast_by_rule[13]['is_future_forecast'] is True
    assert forecast_by_rule[13]['collection_status'] == 'forecast:future'
    assert forecast_by_rule[13]['net_amount'] == Decimal('0')
    assert forecast_by_rule[13]['forecast_amount'] == Decimal('400.00')
    assert forecast_by_rule[14]['is_future_forecast'] is False
    assert forecast_by_rule[14]['collection_status'] == 'forecast:pending_date'


def test_recurring_batch_exposes_existing_line_id():
    today = date(2026, 3, 15)
    contract_line = _make_contract_line(pk=2, amount=Decimal('1200.00'), valid_from=date(2026, 1, 1), valid_to=date(2026, 6, 30))
    rule = SimpleNamespace(
        pk=21,
        id=21,
        contract_line_id=2,
        contract_line=contract_line,
        rule_type='recurring',
        billing_cycle='month',
        billing_cycle_mode='calendar',
        billing_direction='postpay',
        billing_month_offset=1,
        bill_generation_day=1,
        is_month_end=False,
        payment_term_days=30,
        unit_price=Decimal('100.00'),
        quantity=Decimal('1'),
        proration_rule='actual_days',
        rounding_precision='2',
        valid_from=date(2026, 1, 1),
        valid_to=date(2026, 6, 30),
        is_active=True,
        status='effective',
    )
    existing = _make_receivable_line(
        88,
        contract_line,
        rule=rule,
        idempotent_key='rec-line-2-cycle-20260101-20260131',
        period='2026-01',
        rec_date=date(2026, 2, 1),
        due_date=date(2026, 3, 3),
        amount=Decimal('100.00'),
    )
    batches = calculate_receivable_batches(
        [contract_line],
        [rule],
        existing_lines=[existing],
        today=today,
        scan_start=date(2026, 1, 1),
        scan_end=date(2026, 6, 30),
    )
    jan_batch = next(b for b in batches if b.billing_period == '2026-01')
    feb_batch = next(b for b in batches if b.billing_period == '2026-02')
    assert jan_batch.existing_line_id == 88
    assert feb_batch.existing_line_id is None


def test_revenue_contract_template_merges_reconciliation_into_forecast_card():
    template = (
        PACKAGE_ROOT / 'templates' / 'netbox_contract' / 'revenue_contract.html'
    ).read_text(encoding='utf-8-sig')

    # 上方合并卡片保留 #contract-chain 锚点与未来预测开关，外层取消“合同结构与条款”套框
    assert 'id="contract-chain"' in template
    assert '合同结构与条款' not in template
    assert '应收对账' in template
    assert '应收批次与综合对账' not in template
    assert 'name="event_include_future"' in template
    assert '显示未到期账期' in template
    assert '待出账' in template
    assert 'revenuecontract_event_export' in template

    # 旧的重复预测表、综合对账 Tab、应收账单 Tab、系统集成 Tab 及“按XXX组织”字样均已移除
    assert '{% for b in ws.forecast_batches %}' not in template
    assert 'data-bs-toggle="tab" href="#contract-chain"' not in template
    assert 'data-bs-toggle="tab" href="#contract-receivable"' not in template
    assert 'id="contract-receivable"' not in template
    assert 'id="contract-fields"' not in template
    assert '系统集成与属性' not in template
    assert '按合同项组织' not in template
    assert '按发票组织' not in template
    assert '按回款流水组织' not in template

    # 下方 Tab 默认激活发票台账
    assert '<a class="nav-link active" data-bs-toggle="tab" href="#contract-invoice" role="tab">发票台账</a>' in template
    assert '<div class="tab-pane active" id="contract-invoice" role="tabpanel">' in template

    # 精简重复信息断言：同日不重复显示区间、单项目无订单隐藏项目/订单列、合同项/规则去掉合同前缀
    assert 'row.service_start == row.service_end' in template
    assert 'detail.show_project_order_col' in template
    assert 'row.contract_line.charge_item' in template
    assert 'row.rule.get_rule_type_display' in template
    # 方案2：单列三层堆叠对比 Bar（应收 / 开票 / 回款）
    assert '<th>应收 / 开票 / 回款</th>' in template
    assert 'class="rev-money-bars"' in template
    assert 'row.invoice_bar_pct' in template
    assert 'row.receipt_bar_pct' in template

    # NetBox 标准行按钮：可用实心填充，不可用白底灰框
    actions = (
        PACKAGE_ROOT / 'templates' / 'netbox_contract' / 'inc' / 'revenue_settlement_actions.html'
    ).read_text(encoding='utf-8-sig')
    assert 'btn-outline-primary' not in actions
    assert 'btn-outline-warning' not in actions
    assert 'btn-outline-success' not in actions
    assert 'btn btn-sm btn-primary' in actions
    assert 'btn btn-sm btn-warning' in actions
    assert 'btn btn-sm btn-success' in actions
    assert 'btn btn-sm btn-outline-secondary" disabled' in actions
