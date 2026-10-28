# 收入合同对象 ER 图（当前代码）

整理日期：2026-10-23。依据 `netbox_contract/models.py` 与迁移 `0058`，反映仓库模型定义；未连接运行环境核实数据库迁移应用状态。

## 1. 范围与图例

当前收入域共 **19 个实体、34 条外键关系、1 组显式多对多关系**（合同与项目，通过合同项目关联表）。以下分图覆盖全部实体和外键。发票映射、回款分配还分别实现应收与发票明细、应收与回款的业务多对多关系。

- `||`：每条子记录必须关联一个父记录；`o|`：可以不关联，最多关联一个父记录。
- `o{`：每个父记录可以关联零到多条子记录。
- 虚线统一表示非标识关系：各实体有独立主键，外键不是主键组成部分；虚线不表示可空。
- `PK` 主键，`FK` 外键，`UK` 单字段唯一；联合唯一、条件唯一见第 6 节。
- 每个分组展示其子实体的全部外键和部分业务字段；上游实体作为上下文重复出现时简化字段。
- 省略 NetBox 通用字段（创建/更新时间、自定义字段、标签等）；`bigint` 表示逻辑主键/外键类型，具体类型以部署环境为准。

**与旧图的差异：**迁移 `0058` 已删除 `RevenueReceivablePlan`、`RevenueReceivablePlanVersion` 及相关外键。当前由计费规则直接驱动应收，应收明细直接记录SLA扣款。旧版文档和图片中的应收计划对象不适用于当前代码。

## 2. 合同结构

客户 → 项目/合同 → 订单、合同版本、合同项。合同与项目为多对多；合同项必须归属合同、版本和项目，可以选择关联订单。

```mermaid
erDiagram
    RevenueCustomer ||..o{ RevenueProject : "客户 / customer"
    RevenueCustomer ||..o{ RevenueContract : "客户 / customer"
    RevenueContract ||..o{ RevenueContractProject : "合同 / contract"
    RevenueProject ||..o{ RevenueContractProject : "项目 / project"
    RevenueContract ||..o{ RevenueOrder : "合同 / contract"
    RevenueProject ||..o{ RevenueOrder : "项目 / project"
    RevenueContract ||..o{ RevenueContractVersion : "合同 / contract"
    RevenueContract ||..o{ RevenueContractLine : "合同 / contract"
    RevenueContractVersion ||..o{ RevenueContractLine : "合同版本 / contract_version"
    RevenueProject ||..o{ RevenueContractLine : "项目 / project"
    RevenueOrder o|..o{ RevenueContractLine : "订单/开工单 / revenue_order"
    RevenueCustomer["客户 / RevenueCustomer"] {
        bigint id PK "主键"
        string name UK "名称"
        string usci UK "统一社会信用代码"
    }
    RevenueProject["项目 / RevenueProject"] {
        bigint id PK "主键"
        bigint customer_id FK "客户"
        string name "名称"
        string status "状态"
    }
    RevenueContract["收入合同 / RevenueContract"] {
        bigint id PK "主键"
        bigint customer_id FK "客户"
        string contract_code UK "合同编号"
        string name "合同名称"
        string contract_type "合同计费类型"
        decimal total_amount "合同总金额；可空"
        string status "状态"
    }
    RevenueContractProject["合同项目关联 / RevenueContractProject"] {
        bigint id PK "主键"
        bigint contract_id FK "合同"
        bigint project_id FK "项目"
    }
    RevenueOrder["订单/开工单 / RevenueOrder"] {
        bigint id PK "主键"
        bigint contract_id FK "合同"
        bigint project_id FK "项目"
        string order_code "订单/开工单编号"
        decimal amount "订单金额"
        string status "状态"
    }
    RevenueContractVersion["合同版本 / RevenueContractVersion"] {
        bigint id PK "主键"
        bigint contract_id FK "合同"
        string version_code "版本号"
        string change_type "变更类型"
        string status "状态"
    }
    RevenueContractLine["合同项 / RevenueContractLine"] {
        bigint id PK "主键"
        bigint contract_id FK "合同"
        bigint contract_version_id FK "合同版本"
        bigint project_id FK "项目"
        bigint revenue_order_id FK "订单/开工单；可空"
        string charge_item "收费项"
        decimal unit_price "单价"
        decimal quantity "数量"
        string status "状态"
    }
```

## 3. 计费与应收

周期性规则按账期生成应收；阶段性和一次性规则按规则约定的应收日期生成。应收明细是开票映射、回款核销和SLA扣款的中心。

```mermaid
erDiagram
    RevenueContractLine ||..o{ RevenueBillingRule : "合同项 / contract_line"
    RevenueContractVersion ||..o{ RevenueBillingRule : "合同版本 / contract_version"
    RevenueContractLine ||..o{ RevenueBillingSegment : "合同项 / contract_line"
    RevenueBillingRule ||..o{ RevenueBillingSegment : "计费规则 / billing_rule"
    RevenueReceivableLine o|..o{ RevenueBillingSegment : "应收明细 / receivable_line"
    RevenueCustomer ||..o{ RevenueReceivableBill : "客户 / customer"
    RevenueContract ||..o{ RevenueReceivableBill : "合同 / contract"
    RevenueProject o|..o{ RevenueReceivableBill : "项目 / project"
    RevenueReceivableBill ||..o{ RevenueReceivableLine : "应收账单 / bill"
    RevenueContractLine ||..o{ RevenueReceivableLine : "合同项 / contract_line"
    RevenueBillingRule ||..o{ RevenueReceivableLine : "计费规则 / billing_rule"
    RevenueCustomer["客户 / RevenueCustomer"] {
        bigint id PK "主键"
        string name UK "名称"
        string usci UK "统一社会信用代码"
    }
    RevenueProject["项目 / RevenueProject"] {
        bigint id PK "主键"
        string name "名称"
        string status "状态"
    }
    RevenueContract["收入合同 / RevenueContract"] {
        bigint id PK "主键"
        string contract_code UK "合同编号"
        string name "合同名称"
        string contract_type "合同计费类型"
        decimal total_amount "合同总金额；可空"
        string status "状态"
    }
    RevenueContractVersion["合同版本 / RevenueContractVersion"] {
        bigint id PK "主键"
        string version_code "版本号"
        string change_type "变更类型"
        string status "状态"
    }
    RevenueContractLine["合同项 / RevenueContractLine"] {
        bigint id PK "主键"
        string charge_item "收费项"
        decimal unit_price "单价"
        decimal quantity "数量"
        string status "状态"
    }
    RevenueBillingRule["计费规则 / RevenueBillingRule"] {
        bigint id PK "主键"
        bigint contract_line_id FK "合同项"
        bigint contract_version_id FK "合同版本"
        string rule_type "计费方式"
        decimal fixed_amount "固定阶段金额；可空"
        decimal milestone_percentage "阶段比例%；可空"
        decimal total_cap_amount "阶段总限额；可空"
        decimal unit_price "计费单价；可空"
        decimal quantity "计费数量；可空"
        string billing_cycle "计费周期"
        int payment_term_days "付款期限天数"
        string status "状态"
    }
    RevenueBillingSegment["计费分段 / RevenueBillingSegment"] {
        bigint id PK "主键"
        bigint contract_line_id FK "合同项"
        bigint billing_rule_id FK "计费规则"
        bigint receivable_line_id FK "应收明细；可空"
        date segment_start "分段开始"
        date segment_end "分段结束"
        decimal amount "金额"
        json billing_rule_snapshot "计费规则快照"
    }
    RevenueReceivableBill["应收账单 / RevenueReceivableBill"] {
        bigint id PK "主键"
        bigint customer_id FK "客户"
        bigint contract_id FK "合同"
        bigint project_id FK "项目；可空"
        string bill_code UK "应收账单编号"
        string billing_period "账期"
        date receivable_date "应收日期"
        date due_date "到期日期"
        decimal net_amount "应收净额"
    }
    RevenueReceivableLine["应收明细 / RevenueReceivableLine"] {
        bigint id PK "主键"
        bigint bill_id FK "应收账单"
        bigint contract_line_id FK "合同项"
        bigint billing_rule_id FK "计费规则"
        string canonical_period "服务账期"
        decimal amount "原始金额"
        decimal sla_deduction "SLA扣款"
        decimal net_amount "应收净额"
        string idempotent_key "幂等键"
        string status "出账状态"
        json calculation_snapshot "计算依据快照"
    }
```

- 计费分段的应收明细可空，并且是普通外键：一条应收明细可以对应多个计费分段。
- 账单的项目可空，但客户和合同必填。

## 4. 开票与回款

应收明细与发票明细通过发票映射实现多对多金额对应；回款与应收明细通过回款分配实现多对多核销。

```mermaid
erDiagram
    RevenueCustomer ||..o{ RevenueInvoice : "客户 / customer"
    RevenueInvoice ||..o{ RevenueInvoiceLine : "发票 / invoice"
    RevenueReceivableLine ||..o{ RevenueInvoiceMapping : "应收明细 / receivable_line"
    RevenueInvoiceLine ||..o{ RevenueInvoiceMapping : "发票明细 / invoice_line"
    RevenueCustomer ||..o{ RevenueReceipt : "客户 / customer"
    RevenueReceipt ||..o{ RevenueReceiptAllocation : "回款 / receipt"
    RevenueReceivableLine ||..o{ RevenueReceiptAllocation : "应收明细 / receivable_line"
    RevenueInvoiceMapping o|..o{ RevenueReceiptAllocation : "发票映射 / invoice_mapping"
    RevenueCustomer["客户 / RevenueCustomer"] {
        bigint id PK "主键"
        string name UK "名称"
        string usci UK "统一社会信用代码"
    }
    RevenueReceivableLine["应收明细 / RevenueReceivableLine"] {
        bigint id PK "主键"
        string canonical_period "服务账期"
        decimal amount "原始金额"
        decimal sla_deduction "SLA扣款"
        decimal net_amount "应收净额"
        string idempotent_key "幂等键"
        string status "出账状态"
        json calculation_snapshot "计算依据快照"
    }
    RevenueInvoice["发票 / RevenueInvoice"] {
        bigint id PK "主键"
        bigint customer_id FK "客户"
        string invoice_code UK "发票号码"
        date invoice_date "开票日期"
        decimal amount "发票金额"
    }
    RevenueInvoiceLine["发票明细 / RevenueInvoiceLine"] {
        bigint id PK "主键"
        bigint invoice_id FK "发票"
        int line_no "明细行号"
        string item_name "项目名称"
        decimal amount "金额"
    }
    RevenueInvoiceMapping["发票映射 / RevenueInvoiceMapping"] {
        bigint id PK "主键"
        bigint receivable_line_id FK "应收明细"
        bigint invoice_line_id FK "发票明细"
        decimal mapped_amount "映射金额"
        string status "状态"
    }
    RevenueReceipt["回款 / RevenueReceipt"] {
        bigint id PK "主键"
        bigint customer_id FK "客户"
        string bank_flow_no UK "银行流水号"
        date receipt_date "到账日期"
        decimal amount "到账金额"
        decimal allocated_total "已分配金额"
        decimal unallocated_amount "待分配余额"
    }
    RevenueReceiptAllocation["回款分配 / RevenueReceiptAllocation"] {
        bigint id PK "主键"
        bigint receipt_id FK "回款"
        bigint receivable_line_id FK "应收明细"
        bigint invoice_mapping_id FK "发票映射；可空"
        decimal allocated_amount "分配金额"
        string allocation_type "分配类型"
        string status "状态"
    }
```

发票、回款没有直接关联收入合同的外键，合同归属通过应收明细 → 合同项/应收账单追溯。回款分配的 `invoice_mapping` 可空，因此不要求先关联发票。

## 5. 同步日志

```mermaid
erDiagram
    RevenueSyncLog["同步日志 / RevenueSyncLog"] {
        bigint id PK "主键"
        string source_system "来源系统"
        string entity_type "实体类型"
        string entity_id "本地实体ID"
        string external_id "外部系统ID"
        string sync_direction "同步方向"
        string sync_status "同步状态"
    }
```

同步日志使用 `entity_type + entity_id` 记录业务对象标识，**没有数据库外键，也没有 GenericForeignKey**，因此不绘制关系线。合同、发票、回款上的 `sync_log` 是文本字段，不是指向日志实体的外键。

## 6. 关键约束与字段辨析

| 实体 | 数据库唯一约束 |
| --- | --- |
| 客户 | `name`、`usci` 分别全局唯一 |
| 项目 | `customer + name` 唯一 |
| 收入合同 | `contract_code` 全局唯一 |
| 合同项目关联 | `contract + project` 唯一 |
| 订单/开工单 | `contract + project + order_code` 唯一 |
| 合同版本 | `contract + version_code` 唯一；每份合同最多一个 `status=effective` 的版本 |
| 应收账单 | `bill_code` 全局唯一 |
| 应收明细 | 仅 `status=active` 时，`idempotent_key` 唯一 |
| 发票 | `invoice_code` 全局唯一 |
| 发票明细 | `invoice + line_no` 唯一 |
| 发票映射 | 仅 `status=active` 时，`receivable_line + invoice_line` 唯一 |
| 回款 | `bank_flow_no` 全局唯一 |

- 合同项通过 `revenue_order` 外键关联订单。
- 合同类型、产品分类、状态、负责人和签约主体等是枚举或字符串，不是独立实体。
- 模型 `clean()` 校验版本属于合同、项目与合同客户一致、订单与合同项归属等业务关系。外键本身不能保证这些跨对象一致性，普通 `save()` 也不会自动调用大多数模型的 `full_clean()`。
- 应收净额为 `amount - sla_deduction`；发票映射和回款分配分别保存覆盖金额，汇总字段不替代明细事实。

