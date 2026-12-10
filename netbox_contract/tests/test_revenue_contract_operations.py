from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def test_billing_rule_details_render_fields_for_each_rule_type():
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, str(PACKAGE_ROOT.parent / 'testing/check_rule_details.py')],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_version_pdf_modal_javascript():
    import shutil
    import subprocess

    node = shutil.which('node')
    if node is None:
        import pytest
        pytest.skip('Node.js is required for the PDF modal check')
    result = subprocess.run(
        [node, str(PACKAGE_ROOT.parent / 'testing/check_version_pdf_modal.js')],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_revenue_contract_template_has_in_place_operations():
    template = (
        PACKAGE_ROOT / 'templates' / 'netbox_contract' / 'revenue_contract.html'
    ).read_text(encoding='utf-8-sig')
    template += (
        PACKAGE_ROOT / 'templates' / 'netbox_contract' / 'inc' / 'revenue_rule_sections.html'
    ).read_text(encoding='utf-8-sig')
    template += (
        PACKAGE_ROOT / 'templates' / 'netbox_contract' / 'inc' / 'revenue_settlement_actions.html'
    ).read_text(encoding='utf-8-sig')

    # 1. 顶部操作栏有“快速新建”下拉菜单，包含版本、合同项、项目关联等
    assert '快速新建' in template
    assert 'revenuecontractversion_add' in template
    assert 'revenuecontractline_add' in template
    assert 'revenuecontractproject_add' in template

    # 2. 合同结构 Tab 包含合同版本管理卡片和项目关联卡片
    assert '合同版本 ({{ ws.versions|length }})' in template
    assert '新增版本' in template
    assert 'revenuecontractversion_edit' in template
    assert 'revenuecontractversion_delete' in template

    assert '关联项目 ({{ ws.projects|length }})' in template
    assert '关联项目' in template
    assert 'revenuecontractproject_delete' in template

    # 3. 合同项表格包含新增、编辑、删除以及为该项添加计费规则
    assert '新增合同项' in template
    assert 'revenuecontractline_edit' in template
    assert 'revenuecontractline_delete' in template
    assert 'revenuebillingrule_add' in template
    assert 'revenuebillingrule_edit' in template
    assert 'revenuebillingrule_delete' in template
    assert '展开/收起计费规则' in template

    # 4. 验证 return_url 机制在各链接中闭环（使用 %23 避免浏览器截断锚点）
    assert 'return_url={{ request.path }}%23contract-structure' in template

    # 5. 验证首屏关键数量卡片展示当前生效版本
    assert '当前版本' in template
    assert 'overview.effective_version' in template

    # 6. 验证阶段一 (P0) 财务执行闭环操作与Split Dropdown
    # 应收账单、向导与SLA扣款
    assert 'revenuecontract_review' in template
    assert '核对账单' in template
    assert '手工新增应收账单' not in template
    assert 'revenuereceivablebill_add' not in template
    assert 'revenuereceivablebill_edit' in template
    assert 'revenuereceivablebill_delete' in template
    assert '商务协同' in template
    assert "{% revenue_status_badge row.bill 'coordination_status' %}" in template
    assert 'revenueadjustmentrecord_add' not in template
    assert 'revenueadjustmentrecord_edit' not in template
    assert 'revenueadjustmentrecord_delete' not in template

    # 发票与核销
    assert "kind='invoice'" in template
    assert '新建并关联发票' in template
    assert 'revenueinvoice_edit' in template
    assert 'revenueinvoice_delete' in template
    assert '关联已有发票' in template

    # 回款与分配
    assert "kind='receipt'" in template
    assert '登记并分配回款' in template
    assert 'revenuereceipt_edit' in template
    assert 'revenuereceipt_delete' in template
    assert '分配已有回款' in template
    assert 'revenuereceiptallocation_edit' in template
    assert 'revenuereceiptallocation_delete' in template

    # 7. 验证阶段二 (P1) 履约驱动管理操作与Split Dropdown
    # 订单/开工单卡片与操作
    assert 'revenueorder_add' in template
    assert 'revenueorder_edit' in template
    assert 'revenueorder_delete' in template

    # 里程碑达成/触发事件记录与操作
    assert 'revenuetriggerrecord_add' not in template
    assert 'revenuetriggerrecord_edit' not in template
    assert 'revenuetriggerrecord_delete' not in template

    # 8. 验证阶段三 (P3) 合同自身生命周期与插件扩展
    assert 'revenuecontract_edit' in template
    assert 'revenuecontract_delete' in template
    assert 'revenuecontract_changelog' in template
    assert 'plugin_left_page' in template
    assert 'plugin_right_page' in template
    assert 'plugin_full_width_page' in template

    # 9. 验证经营看板与合同维护模式切换
    assert 'revenuecontract_executive' in template
    assert '合同维护' in template
    assert '经营看板' in template
    assert '全景' not in template


def test_revenue_forms_include_contract_submodel_customizations():
    source = (PACKAGE_ROOT / 'forms.py').read_text(encoding='utf-8-sig')

    assert 'class RevenueContractVersionForm(RevenueModelForm):' in source
    assert 'class RevenueContractProjectForm(RevenueModelForm):' in source
    assert 'class RevenueBillingRuleForm(RevenueModelForm):' in source
    assert 'class RevenueTriggerRecordForm' not in source
    assert 'contract_line = DynamicModelChoiceField(' in source


def test_revenue_coordination_status_fields_and_overview():
    models_source = (PACKAGE_ROOT / 'models.py').read_text(encoding='utf-8-sig')
    assert 'class RevenueCoordinationStatusChoices(ChoiceSet):' in models_source
    assert "key = 'RevenueReceivableBill.coordination_status'" in models_source
    assert 'coordination_status = models.CharField(' in models_source
    assert 'expected_pay_date = models.DateField(' in models_source
    assert 'coordination_notes = models.CharField(' in models_source

    # 验证总览模板包含协同筛选与KPI
    overview_template = (
        PACKAGE_ROOT / 'templates' / 'netbox_contract' / 'revenue_receivable_overview.html'
    ).read_text(encoding='utf-8-sig')
    assert 'name="coordination_status"' in overview_template
    assert '已协调·可回款' in overview_template
    assert 'ready_to_collect' in overview_template

    # 验证 views.py 中 choices 解包为标准二元组，避免 ChoiceSet 3-tuple 导致 unpack 异常
    views_source = (PACKAGE_ROOT / 'views.py').read_text(encoding='utf-8-sig')
    assert '(item[0], item[1])' in views_source


def test_revenue_contract_views_use_distinct_templates():
    views_source = (PACKAGE_ROOT / 'views.py').read_text(encoding='utf-8-sig')
    assert "class RevenueContractVisualView" in views_source
    assert "template_name = 'netbox_contract/revenue_contract_visual.html'" in views_source
    assert "class RevenueContractExecutiveView" in views_source
    assert "template_name = 'netbox_contract/revenue_contract_executive.html'" in views_source


def test_revenue_billing_rule_filterset_declares_contract_line_id():
    filterset_source = (PACKAGE_ROOT / 'filtersets.py').read_text(encoding='utf-8-sig')
    assert 'class RevenueBillingRuleFilterSet(NetBoxModelFilterSet):' in filterset_source
    assert "contract_line_id = django_filters.NumberFilter(field_name='contract_line_id')" in filterset_source
    assert "contract_version_id = django_filters.NumberFilter(field_name='contract_version_id')" in filterset_source


def test_revenue_contract_return_url_anchors_are_encoded():
    template = (
        PACKAGE_ROOT / 'templates' / 'netbox_contract' / 'revenue_contract.html'
    ).read_text(encoding='utf-8-sig')
    # 断言无裸露未经编码的 hash 锚点
    assert 'return_url={{ request.path }}#' not in template
    # 断言包含安全编码的 return_url 锚点与前端自动切换 Tab 脚本
    assert 'return_url={{ request.path }}%23contract-chain' in template
    assert 'return_url={{ request.path }}%23contract-structure' in template
    assert 'window.location.hash' in template
    assert 'bootstrap.Tab' in template
    # 断言词汇规范化
    assert '应收对账' in template
    assert '全链路' not in template
