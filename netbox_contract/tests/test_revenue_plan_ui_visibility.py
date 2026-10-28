from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def test_runtime_queries_do_not_reference_removed_plan_models_or_relations():
    import ast

    removed = {
        'receivable_plan', 'plan_version', 'RevenueReceivablePlan', 'RevenueReceivablePlanVersion',
        'trigger_record', 'trigger_records', 'RevenueTriggerRecord',
    }
    for path in [PACKAGE_ROOT / 'views.py', * (PACKAGE_ROOT / 'services').glob('*.py')]:
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                assert node.attr not in removed, (path.name, node.lineno, node.attr)
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {'select_related', 'prefetch_related', 'filter', 'exclude', 'order_by'}):
                names = [arg.value for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)]
                names.extend(keyword.arg for keyword in node.keywords if keyword.arg)
                for name in names:
                    assert not (set(name.lstrip('-').split('__')) & removed), (path.name, node.lineno, name)


def test_revenue_contract_hides_receivable_plan_primary_actions():
    template = (
        PACKAGE_ROOT / 'templates' / 'netbox_contract' / 'revenue_contract.html'
    ).read_text(encoding='utf-8-sig')

    assert '应收计划' not in template
    assert '计划—当前—实际三线' not in template
    assert 'receivable-plan-tracks' not in template
    assert 'revenuereceivableplan_add' not in template
    assert '生成应收' in template


def test_revenue_navigation_hides_plan_and_version_entries():
    navigation = (PACKAGE_ROOT / 'navigation.py').read_text(encoding='utf-8-sig')

    assert "('revenuereceivableplan'," not in navigation
    assert "('revenuereceivableplanversion'," not in navigation
    assert "('revenuetriggerrecord'," not in navigation
    assert "('revenueadjustmentrecord'," not in navigation


def test_revenue_contract_context_uses_timeline_view_profile():
    views = (PACKAGE_ROOT / 'views.py').read_text(encoding='utf-8-sig')

    assert 'build_timeline_view_profile' in views
    assert 'default_timeline_filter' in views
    assert 'unified_timeline.update(timeline_profile)' in views


def test_revenue_contract_maintenance_view_focuses_on_maintenance_and_removes_heavy_charts():
    template = (
        PACKAGE_ROOT / 'templates' / 'netbox_contract' / 'revenue_contract.html'
    ).read_text(encoding='utf-8-sig')

    # 验证重型时序时间轴与周期矩阵已从维护台中剥离
    assert 'id="receivable-timeline"' not in template
    assert 'id="periodic-billing-matrix"' not in template
    assert 'id="hybrid-order-lanes"' not in template
    assert 'id="hybrid-charge-lanes"' not in template
    # 验证核心维护卡片与链路核对在位
    assert 'id="contract-structure"' in template
    assert 'id="contract-chain"' in template
    assert 'id="contract-receivable"' in template
    assert '综合对账' in template
    assert '全链路核对' not in template
    assert '应收账单' in template
    assert '发票台账' in template
    assert '回款流水' in template


def test_revenue_contract_status_badge_uses_choice_color():
    template = (
        PACKAGE_ROOT / 'templates' / 'netbox_contract' / 'revenue_contract.html'
    ).read_text(encoding='utf-8-sig')

    assert '{% badge object.get_status_display bg_color=object.get_status_color %}' in template
    assert 'class="badge text-bg-secondary">{{ object.get_status_display' not in template


def test_revenue_contract_hides_all_monthly_receivable_calendars():
    template = (
        PACKAGE_ROOT / 'templates' / 'netbox_contract' / 'revenue_contract.html'
    ).read_text(encoding='utf-8-sig')

    assert 'id="hybrid-month-calendar"' not in template
    assert 'ws.calendar.months' not in template
    assert 'ws.hybrid_month_summary.months' not in template
    assert 'id="contract-chain"' in template
    assert 'id="contract-receivable"' in template


def test_revenue_forms_use_explicit_business_field_whitelists():
    source = (PACKAGE_ROOT / 'forms.py').read_text(encoding='utf-8-sig')

    assert '_REVENUE_FORM_FIELDS = {' in source
    revenue_source = source.split('_REVENUE_FORM_FIELDS =', 1)[1]
    assert "'fields': '__all__'" not in revenue_source
    assert "fields = '__all__'" not in revenue_source
    assert "'fields': _REVENUE_FORM_FIELDS[_revenue_model]" in revenue_source
    assert 'fields = _REVENUE_FORM_FIELDS[RevenueOrder]' in revenue_source
    assert 'fields = _REVENUE_FORM_FIELDS[RevenueContractLine]' in revenue_source


def test_revenue_forms_localize_remaining_english_labels():
    model_source = (PACKAGE_ROOT / 'models.py').read_text(encoding='utf-8-sig')
    form_source = (PACKAGE_ROOT / 'forms.py').read_text(encoding='utf-8-sig')

    for field_name, label in {
        'billing_rule': '计费规则',
        'receivable_date': '应收日期',
        'due_date': '到期日期',
        'receipt': '回款',
        'receivable_line': '应收明细',
    }.items():
        assert f"'{field_name}': '{label}'" in model_source

    assert 'class RevenueModelForm(NetBoxModelForm):' in form_source
    assert 'def _localize_framework_labels(self):' in form_source
    assert 'self._localize_framework_labels()' in form_source
    assert "changelog_field = self.fields.get('changelog_message')" in form_source
    assert "changelog_field.label = _('变更说明')" in form_source
    assert '(RevenueModelForm,)' in form_source
    assert 'class RevenueOrderForm(RevenueModelForm):' in form_source
    assert 'class RevenueContractLineForm(RevenueModelForm):' in form_source
