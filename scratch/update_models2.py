with open('netbox_contract/models.py', 'r', encoding='utf-8') as f:
    text = f.read()

old_block = """        RevenueReceivablePlan: {
            'plan_code': '计划编号', 'contract': '合同', 'contract_line': '合同项',
            'billing_rule': '计费规则', 'charge_item': '收费项', 'order_id': '订单号', 'status': '状态',
        },
        RevenueReceivablePlanVersion: {
            'plan': '应收计划', 'version_no': '版本号', 'trigger_type': '触发方式',
            'trigger_event': '触发节点', 'offset_days': '触发后天数', 'planned_date': '计划日期',
            'planned_amount': '计划金额', 'effective_from': '生效日期', 'change_reason': '变更原因',
            'is_current': '当前版本',
        },
        RevenueTriggerRecord: {
            'plan': '应收计划', 'billing_rule': '计费规则', 'plan_version': '计划版本',
            'trigger_event': '触发节点',
            'actual_trigger_date': '实际触发日期', 'status': '状态', 'source_system': '来源系统',
            'external_id': '外部系统ID', 'notes': '说明',
        },
        RevenueAdjustmentRecord: {
            'plan': '应收计划', 'receivable_line': '应收明细', 'adjustment_type': '调整类型',"""

new_block = """        RevenueTriggerRecord: {
            'contract_line': '合同项', 'billing_rule': '计费规则', 'event_code': '单据号',
            'trigger_event': '触发节点', 'expected_trigger_date': '预计触发日期',
            'actual_trigger_date': '实际触发日期', 'event_amount': '确认金额', 'status': '状态',
            'source_system': '来源系统', 'external_id': '外部系统ID', 'notes': '说明',
        },
        RevenueAdjustmentRecord: {
            'receivable_line': '应收明细', 'adjustment_type': '调整类型',"""

text = text.replace(old_block.replace('\n', '\r\n'), new_block.replace('\n', '\r\n'))
text = text.replace(old_block, new_block)

# 同时更新 RevenueSyncEntityTypeChoices
old_choices = """        ('revenue_receivable_plan', _('应收计划')),
        ('revenue_receivable_plan_version', _('应收计划版本')),"""

new_choices = ""

text = text.replace(old_choices.replace('\n', '\r\n'), "")
text = text.replace(old_choices, "")

with open('netbox_contract/models.py', 'w', encoding='utf-8', newline='\r\n') as f:
    f.write(text)

print("Updated cleanups successfully.")
