import re

with open('netbox_contract/models.py', 'r', encoding='utf-8') as f:
    content = f.read()

# 1. 替换 choices
old_choices = """class RevenuePlanTriggerTypeChoices(ChoiceSet):
    key = 'RevenueReceivablePlanVersion.trigger_type'
    CHOICES = [
        ('fixed_date', _('固定日期'), 'blue'),
        ('trigger_offset', _('条件触发'), 'purple'),
        ('estimated_date', _('预计日期'), 'yellow'),
    ]


class RevenuePlanStatusChoices(ChoiceSet):
    key = 'RevenueReceivablePlan.status'
    CHOICES = [
        ('draft', _('草稿'), 'grey'),
        ('effective', _('生效'), 'green'),
        ('closed', _('已关闭'), 'blue'),
        ('canceled', _('已取消'), 'red'),
    ]"""

new_choices = """class RevenueStageAmountModeChoices(ChoiceSet):
    key = 'RevenueBillingRule.stage_amount_mode'
    CHOICES = [
        ('full', _('单次全额'), 'blue'),
        ('per_event', _('分批交付'), 'purple'),
    ]


class RevenueLineStatusActiveChoices(ChoiceSet):
    key = 'RevenueReceivableLine.status'
    CHOICES = [
        ('active', _('有效'), 'green'),
        ('canceled', _('已作废'), 'red'),
    ]"""

content = content.replace(old_choices.replace('\n', '\r\n'), new_choices.replace('\n', '\r\n'))
content = content.replace(old_choices, new_choices)

# 2. 替换 RevenueBillingRule 与 RevenueBillingSegment
old_billing_rule_and_segment = """class RevenueBillingRule(ContractBaseModel):
    contract_line = models.ForeignKey(RevenueContractLine, on_delete=models.CASCADE, related_name='billing_rules')
    contract_version = models.ForeignKey(RevenueContractVersion, on_delete=models.PROTECT, related_name='billing_rules')
    rule_type = models.CharField(max_length=50, choices=RevenueBillingRuleTypeChoices)
    trigger_event = models.CharField(max_length=50, choices=RevenueBillingTriggerEventChoices, blank=True)
    trigger_offset_days = models.PositiveIntegerField(
        default=0,
        help_text=_('阶段或一次性规则在业务事件确认后，延后多少天形成应收。'),
    )
    billing_cycle = models.CharField(max_length=50, choices=RevenueBillingCycleChoices, blank=True)
    billing_direction = models.CharField(max_length=50, choices=RevenueBillingDirectionChoices, blank=True)
    bill_generation_day = models.PositiveSmallIntegerField(blank=True, null=True)
    proration_rule = models.CharField(max_length=50, choices=RevenueProrationRuleChoices)
    rounding_precision = models.CharField(max_length=20, choices=RevenueRoundingPrecisionChoices)
    is_active = models.BooleanField(default=True)
    status = models.CharField(max_length=50, choices=RevenueApprovalStatusChoices)

    class Meta:
        ordering = ('contract_line', 'rule_type')
        verbose_name = _('收入计费规则')
        verbose_name_plural = _('收入计费规则')

    def clean(self):
        super().clean()
        if self.rule_type == 'recurring':
            if (
                not self.billing_cycle
                or not self.billing_direction
                or self.bill_generation_day is None
                or self.trigger_event
                or self.trigger_offset_days
            ):
                raise ValidationError(_('周期性计费规则必须且只能填写计费周期、计费方向和账单生成日。'))
        elif self.rule_type in ('milestone', 'one_time'):
            if self.billing_cycle or self.billing_direction or self.bill_generation_day is not None or not self.trigger_event:
                raise ValidationError(_('阶段性和一次性计费规则必须且只能填写触发节点。'))

    def __str__(self):
        return f'{self.contract_line} {self.rule_type}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuebillingrule', args=[self.pk])


class RevenueBillingSegment(ContractBaseModel):
    contract_line = models.ForeignKey(RevenueContractLine, on_delete=models.CASCADE, related_name='billing_segments')
    billing_rule = models.ForeignKey(RevenueBillingRule, on_delete=models.PROTECT, related_name='billing_segments')
    segment_start = models.DateField()
    segment_end = models.DateField()
    unit_price = models.DecimalField(max_digits=14, decimal_places=2)
    quantity = models.DecimalField(max_digits=14, decimal_places=2)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    change_trigger = models.CharField(max_length=50, choices=RevenueBillingChangeTriggerChoices)
    billing_rule_snapshot = models.JSONField(default=dict)

    class Meta:
        ordering = ('contract_line', 'segment_start')
        verbose_name = _('收入计费分段')
        verbose_name_plural = _('收入计费分段')

    def __str__(self):
        return f'{self.contract_line} {self.segment_start} - {self.segment_end}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuebillingsegment', args=[self.pk])"""

new_billing_rule_and_segment = """class RevenueBillingRule(ContractBaseModel):
    contract_line = models.ForeignKey(RevenueContractLine, on_delete=models.CASCADE, related_name='billing_rules', verbose_name=_('合同项'))
    contract_version = models.ForeignKey(RevenueContractVersion, on_delete=models.PROTECT, related_name='billing_rules', verbose_name=_('合同版本'))
    rule_type = models.CharField(max_length=50, choices=RevenueBillingRuleTypeChoices, verbose_name=_('收费方式'))
    valid_from = models.DateField(blank=True, null=True, verbose_name=_('生效起始日'))
    valid_to = models.DateField(blank=True, null=True, verbose_name=_('生效截止日'))
    unit_price = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True, verbose_name=_('单价'))
    quantity = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True, verbose_name=_('数量'))
    stage_amount_mode = models.CharField(
        max_length=50,
        choices=RevenueStageAmountModeChoices,
        default='full',
        blank=True,
        verbose_name=_('阶段金额模式'),
    )
    fixed_amount = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True, verbose_name=_('固定金额'))
    milestone_percentage = models.DecimalField(max_digits=5, decimal_places=2, blank=True, null=True, verbose_name=_('阶段比例%'))
    total_cap_amount = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True, verbose_name=_('阶段总限额'))
    trigger_event = models.CharField(max_length=50, choices=RevenueBillingTriggerEventChoices, blank=True, verbose_name=_('触发节点'))
    trigger_offset_days = models.PositiveIntegerField(
        default=0,
        verbose_name=_('触发后天数'),
        help_text=_('阶段或一次性规则在业务事件确认后，延后多少天形成应收。'),
    )
    billing_cycle = models.CharField(max_length=50, choices=RevenueBillingCycleChoices, blank=True, verbose_name=_('计费周期'))
    billing_direction = models.CharField(max_length=50, choices=RevenueBillingDirectionChoices, blank=True, verbose_name=_('结算方向'))
    billing_month_offset = models.IntegerField(
        blank=True,
        null=True,
        verbose_name=_('出账月份偏移'),
        help_text=_('相对出账基准月的月份偏移量。未指定时预付默认0（当月），后付默认1（次月）。显式填0表示当月出账。'),
    )
    bill_generation_day = models.PositiveSmallIntegerField(blank=True, null=True, verbose_name=_('指定账单生成日'))
    is_month_end = models.BooleanField(default=False, verbose_name=_('月末出账'))
    payment_term_days = models.PositiveIntegerField(default=30, verbose_name=_('付款期限天数'))
    proration_rule = models.CharField(max_length=50, choices=RevenueProrationRuleChoices, default='actual_days', verbose_name=_('折算规则'))
    rounding_precision = models.CharField(max_length=20, choices=RevenueRoundingPrecisionChoices, default='2', verbose_name=_('舍入精度'))
    is_active = models.BooleanField(default=True, verbose_name=_('是否启用'))
    status = models.CharField(max_length=50, choices=RevenueApprovalStatusChoices, default='effective', verbose_name=_('状态'))

    class Meta:
        ordering = ('contract_line', 'rule_type')
        verbose_name = _('收入计费规则')
        verbose_name_plural = _('收入计费规则')

    def save(self, *args, **kwargs):
        if self.contract_line_id:
            if self.unit_price is None:
                self.unit_price = self.contract_line.unit_price
            if self.quantity is None:
                self.quantity = self.contract_line.quantity
        if self.rule_type == 'recurring' and self.billing_direction == 'postpay' and self.billing_month_offset is None:
            self.billing_month_offset = 1
        elif self.rule_type == 'recurring' and self.billing_direction == 'prepay' and self.billing_month_offset is None:
            self.billing_month_offset = 0
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.contract_line_id:
            if self.unit_price is None:
                self.unit_price = self.contract_line.unit_price
            if self.quantity is None:
                self.quantity = self.contract_line.quantity
            if self.valid_from is None:
                self.valid_from = self.contract_line.valid_from
            if self.valid_to is None and self.contract_line.valid_to:
                self.valid_to = self.contract_line.valid_to

        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            raise ValidationError(_('计费规则失效日期不能早于生效日期。'))

        # 出账强冻结检查
        if self.pk:
            has_active_lines = (
                self.billing_segments.filter(receivable_line__status='active').exists()
                or self.receivable_lines.filter(status='active').exists()
            )
            if has_active_lines:
                original = RevenueBillingRule.objects.get(pk=self.pk)
                frozen_fields = [
                    'rule_type', 'contract_line_id', 'billing_cycle', 'billing_direction',
                    'trigger_event', 'unit_price', 'quantity', 'fixed_amount',
                    'milestone_percentage', 'is_month_end', 'bill_generation_day',
                ]
                for field in frozen_fields:
                    if getattr(self, field) != getattr(original, field):
                        raise ValidationError(_(f'该计费规则已有有效应收明细出账，禁止修改核心计费属性：{field}。'))

        if self.rule_type == 'recurring':
            if not self.billing_cycle or not self.billing_direction:
                raise ValidationError(_('周期性计费规则必须填写计费周期和结算方向。'))
            if not self.is_month_end and self.bill_generation_day is None:
                raise ValidationError(_('周期性计费规则必须选择月末出账或指定生成日（1-31）。'))
            if not self.is_month_end and (self.bill_generation_day < 1 or self.bill_generation_day > 31):
                raise ValidationError(_('指定账单生成日必须在 1 至 31 日之间。'))
            if self.trigger_event or self.trigger_offset_days:
                raise ValidationError(_('周期性计费规则不能填写触发节点或触发后天数。'))

            # 同一合同项周期性规则有效区间排他校验
            if self.contract_line_id:
                start = self.valid_from or datetime.date.min
                end = self.valid_to or datetime.date.max
                qs = RevenueBillingRule.objects.filter(
                    contract_line_id=self.contract_line_id,
                    rule_type='recurring',
                    is_active=True,
                    status='effective',
                )
                if self.pk:
                    qs = qs.exclude(pk=self.pk)
                for other in qs:
                    other_start = other.valid_from or (other.contract_line.valid_from if other.contract_line_id else datetime.date.min)
                    other_end = other.valid_to or (other.contract_line.valid_to if other.contract_line_id and other.contract_line.valid_to else datetime.date.max)
                    if not (end < other_start or start > other_end):
                        raise ValidationError(_(f'周期性计费规则有效期间 ({start} ~ {end}) 与现有规则 {other} ({other_start} ~ {other_end}) 存在重叠。'))

        elif self.rule_type in ('milestone', 'one_time'):
            if self.billing_cycle or self.billing_direction or self.bill_generation_day is not None or self.is_month_end:
                raise ValidationError(_('阶段性和一次性计费规则不能填写计费周期、结算方向或生成日。'))
            if not self.trigger_event:
                raise ValidationError(_('阶段性和一次性计费规则必须填写触发节点。'))
            if self.milestone_percentage is not None and (self.milestone_percentage <= 0 or self.milestone_percentage > 100):
                raise ValidationError(_('阶段比例必须大于 0% 且不超过 100%。'))

            # 计算阶段总限额
            if self.total_cap_amount is None:
                if self.fixed_amount is not None:
                    self.total_cap_amount = self.fixed_amount
                elif self.milestone_percentage is not None and self.contract_line_id:
                    base_amount = (self.unit_price or Decimal('0')) * (self.quantity or Decimal('0'))
                    self.total_cap_amount = (base_amount * self.milestone_percentage / Decimal('100')).quantize(Decimal('0.01'))
                elif self.contract_line_id:
                    self.total_cap_amount = ((self.unit_price or Decimal('0')) * (self.quantity or Decimal('0'))).quantize(Decimal('0.01'))

    def __str__(self):
        return f'{self.contract_line} {self.get_rule_type_display()}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuebillingrule', args=[self.pk])


class RevenueBillingSegment(ContractBaseModel):
    contract_line = models.ForeignKey(RevenueContractLine, on_delete=models.CASCADE, related_name='billing_segments')
    billing_rule = models.ForeignKey(RevenueBillingRule, on_delete=models.PROTECT, related_name='billing_segments')
    receivable_line = models.ForeignKey(
        'RevenueReceivableLine',
        on_delete=models.CASCADE,
        related_name='segments',
        blank=True,
        null=True,
        verbose_name=_('应收明细'),
    )
    segment_start = models.DateField()
    segment_end = models.DateField()
    unit_price = models.DecimalField(max_digits=14, decimal_places=2)
    quantity = models.DecimalField(max_digits=14, decimal_places=2)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    change_trigger = models.CharField(max_length=50, choices=RevenueBillingChangeTriggerChoices)
    billing_rule_snapshot = models.JSONField(default=dict)

    class Meta:
        ordering = ('contract_line', 'segment_start')
        verbose_name = _('收入计费分段')
        verbose_name_plural = _('收入计费分段')

    def __str__(self):
        return f'{self.contract_line} {self.segment_start} - {self.segment_end}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuebillingsegment', args=[self.pk])"""

content = content.replace(old_billing_rule_and_segment.replace('\n', '\r\n'), new_billing_rule_and_segment.replace('\n', '\r\n'))
content = content.replace(old_billing_rule_and_segment, new_billing_rule_and_segment)

# 3. 移除 RevenueReceivablePlan, RevenueReceivablePlanVersion
# 替换 RevenueTriggerRecord, RevenueAdjustmentRecord, RevenueReceivableLine
old_plans_and_records = """class RevenueReceivablePlan(ContractBaseModel):
    plan_code = models.CharField(max_length=100, unique=True)
    contract = models.ForeignKey(RevenueContract, on_delete=models.CASCADE, related_name='receivable_plans')
    contract_line = models.ForeignKey(RevenueContractLine, on_delete=models.PROTECT, related_name='receivable_plans')
    billing_rule = models.ForeignKey(RevenueBillingRule, on_delete=models.PROTECT, related_name='receivable_plans')
    charge_item = models.CharField(max_length=200)
    order_id = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=50, choices=RevenuePlanStatusChoices, default='draft')

    class Meta:
        ordering = ('contract', 'plan_code')
        verbose_name = _('收入应收计划')
        verbose_name_plural = _('收入应收计划')

    def clean(self):
        super().clean()
        if self.contract_line_id and self.contract_id and self.contract_line.contract_id != self.contract_id:
            raise ValidationError(_('应收计划的合同项必须属于所选合同。'))
        if self.billing_rule_id and self.contract_line_id and self.billing_rule.contract_line_id != self.contract_line_id:
            raise ValidationError(_('应收计划的计费规则必须属于所选合同项。'))

    def __str__(self):
        return f'{self.plan_code} {self.charge_item}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuereceivableplan', args=[self.pk])


class RevenueReceivablePlanVersion(ContractBaseModel):
    plan = models.ForeignKey(RevenueReceivablePlan, on_delete=models.CASCADE, related_name='versions')
    version_no = models.PositiveIntegerField()
    trigger_type = models.CharField(max_length=50, choices=RevenuePlanTriggerTypeChoices)
    trigger_event = models.CharField(max_length=50, choices=RevenueBillingTriggerEventChoices, blank=True)
    offset_days = models.PositiveIntegerField(blank=True, null=True)
    planned_date = models.DateField(blank=True, null=True)
    planned_amount = models.DecimalField(max_digits=14, decimal_places=2)
    effective_from = models.DateField()
    change_reason = models.TextField(blank=True)
    is_current = models.BooleanField(default=False)

    class Meta:
        ordering = ('plan', 'version_no')
        constraints = [
            models.UniqueConstraint(fields=['plan', 'version_no'], name='unique_revenue_plan_version_no'),
            models.UniqueConstraint(
                fields=['plan'],
                condition=models.Q(is_current=True),
                name='unique_current_revenue_plan_version',
            ),
        ]
        verbose_name = _('收入应收计划版本')
        verbose_name_plural = _('收入应收计划版本')

    def clean(self):
        super().clean()
        if self.planned_amount < 0:
            raise ValidationError(_('计划金额不能为负数。'))
        if self.trigger_type == 'fixed_date':
            if not self.planned_date or self.trigger_event or self.offset_days is not None:
                raise ValidationError(_('固定日期计划必须且只能填写计划日期。'))
        elif self.trigger_type == 'trigger_offset':
            if not self.trigger_event or self.offset_days is None or self.planned_date:
                raise ValidationError(_('条件触发计划必须填写触发节点和偏移天数，且不能填写虚假日期。'))
        elif self.trigger_type == 'estimated_date':
            if not self.planned_date or self.offset_days is not None:
                raise ValidationError(_('预计日期计划必须填写预计日期，且不能填写偏移天数。'))

    def __str__(self):
        return f'{self.plan.plan_code} V{self.version_no}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuereceivableplanversion', args=[self.pk])


class RevenueTriggerRecord(ContractBaseModel):
    plan = models.ForeignKey(
        RevenueReceivablePlan,
        on_delete=models.CASCADE,
        related_name='trigger_records',
        blank=True,
        null=True,
    )
    billing_rule = models.ForeignKey(
        RevenueBillingRule,
        on_delete=models.CASCADE,
        related_name='trigger_records',
        blank=True,
        null=True,
    )
    plan_version = models.ForeignKey(
        RevenueReceivablePlanVersion,
        on_delete=models.PROTECT,
        related_name='trigger_records',
        blank=True,
        null=True,
    )
    trigger_event = models.CharField(max_length=50, choices=RevenueBillingTriggerEventChoices)
    actual_trigger_date = models.DateField()
    status = models.CharField(max_length=50, choices=RevenueTriggerRecordStatusChoices, default='confirmed')
    source_system = models.CharField(max_length=50, choices=RevenueSourceSystemChoices)
    external_id = models.CharField(max_length=100, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ('plan', '-actual_trigger_date')
        constraints = [
            models.CheckConstraint(
                condition=models.Q(plan__isnull=False) | models.Q(billing_rule__isnull=False),
                name='revenue_trigger_requires_target',
            ),
        ]
        verbose_name = _('收入应收触发记录')
        verbose_name_plural = _('收入应收触发记录')

    def clean(self):
        super().clean()
        if not self.plan_id and not self.billing_rule_id:
            raise ValidationError(_('触发记录必须关联计费规则；历史数据也可以继续关联应收计划。'))
        if self.plan_version_id and self.plan_version.plan_id != self.plan_id:
            raise ValidationError(_('触发记录的计划版本必须属于所选应收计划。'))
        if self.plan_id and self.billing_rule_id and self.plan.billing_rule_id != self.billing_rule_id:
            raise ValidationError(_('触发记录的应收计划和计费规则必须一致。'))
        if self.billing_rule_id and self.trigger_event != self.billing_rule.trigger_event:
            raise ValidationError(_('触发记录的业务事件必须与计费规则一致。'))

    def __str__(self):
        target = self.plan.plan_code if self.plan_id else str(self.billing_rule)
        return f'{target} {self.get_trigger_event_display()} {self.actual_trigger_date}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuetriggerrecord', args=[self.pk])


class RevenueAdjustmentRecord(ContractBaseModel):
    plan = models.ForeignKey(
        RevenueReceivablePlan,
        on_delete=models.PROTECT,
        related_name='adjustments',
        blank=True,
        null=True,
    )
    receivable_line = models.ForeignKey(
        'RevenueReceivableLine',
        on_delete=models.PROTECT,
        related_name='adjustment_records',
        blank=True,
        null=True,
    )
    adjustment_type = models.CharField(max_length=50, choices=RevenueAdjustmentTypeChoices)
    adjustment_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    reason = models.TextField()
    source_system = models.CharField(max_length=50, choices=RevenueSourceSystemChoices)
    external_id = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=50, choices=RevenueAdjustmentStatusChoices, default='draft')

    class Meta:
        ordering = ('-adjustment_date', '-created')
        constraints = [
            models.CheckConstraint(
                condition=models.Q(plan__isnull=False) | models.Q(receivable_line__isnull=False),
                name='revenue_adjustment_has_target',
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0) | models.Q(amount__lt=0),
                name='revenue_adjustment_nonzero',
            ),
        ]
        verbose_name = _('收入应收调整记录')
        verbose_name_plural = _('收入应收调整记录')

    def clean(self):
        super().clean()
        if not self.plan_id and not self.receivable_line_id:
            raise ValidationError(_('调整记录必须关联应收计划或应收明细。'))
        if self.amount == 0:
            raise ValidationError(_('调整金额不能为零。'))
        if self.plan_id and self.receivable_line_id:
            if self.receivable_line.bill.contract_id != self.plan.contract_id:
                raise ValidationError(_('调整记录关联的计划与应收明细必须属于同一合同。'))

    def __str__(self):
        target = self.plan or self.receivable_line
        return f'{target} {self.get_adjustment_type_display()} {self.amount}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenueadjustmentrecord', args=[self.pk])"""

new_plans_and_records = """class RevenueTriggerRecord(ContractBaseModel):
    contract_line = models.ForeignKey(
        RevenueContractLine,
        on_delete=models.CASCADE,
        related_name='trigger_records',
        verbose_name=_('合同项'),
    )
    billing_rule = models.ForeignKey(
        RevenueBillingRule,
        on_delete=models.CASCADE,
        related_name='trigger_records',
        verbose_name=_('计费规则'),
    )
    event_code = models.CharField(max_length=100, verbose_name=_('事件编号/单据号'))
    trigger_event = models.CharField(max_length=50, choices=RevenueBillingTriggerEventChoices, verbose_name=_('触发节点'))
    expected_trigger_date = models.DateField(blank=True, null=True, verbose_name=_('预计触发日期'))
    actual_trigger_date = models.DateField(blank=True, null=True, verbose_name=_('实际触发日期'))
    event_amount = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True, verbose_name=_('确认金额'))
    event_percentage = models.DecimalField(max_digits=5, decimal_places=2, blank=True, null=True, verbose_name=_('确认比例%'))
    status = models.CharField(max_length=50, choices=RevenueTriggerRecordStatusChoices, default='pending', verbose_name=_('事件状态'))
    source_system = models.CharField(max_length=50, choices=RevenueSourceSystemChoices, blank=True, default='manual', verbose_name=_('来源系统'))
    external_id = models.CharField(max_length=100, blank=True, verbose_name=_('外部标识'))
    notes = models.TextField(blank=True, verbose_name=_('备注说明'))

    class Meta:
        ordering = ('billing_rule', '-created')
        constraints = [
            models.UniqueConstraint(
                fields=['billing_rule', 'event_code'],
                name='unique_rule_event_code',
            ),
        ]
        verbose_name = _('收入应收触发记录')
        verbose_name_plural = _('收入应收触发记录')

    def clean(self):
        super().clean()
        if self.billing_rule_id:
            if not self.contract_line_id:
                self.contract_line = self.billing_rule.contract_line
            elif self.contract_line_id != self.billing_rule.contract_line_id:
                raise ValidationError(_('触发记录的合同项必须与所选计费规则一致。'))
            if not self.trigger_event:
                self.trigger_event = self.billing_rule.trigger_event
            elif self.trigger_event != self.billing_rule.trigger_event:
                raise ValidationError(_('触发记录的触发节点必须与计费规则一致。'))

        if self.status == 'confirmed' and not self.actual_trigger_date:
            raise ValidationError(_('已确认的触发记录必须填写实际触发日期。'))

        # 出账冻结防护
        if self.pk:
            has_active_lines = self.receivable_lines.filter(status='active').exists()
            if has_active_lines:
                original = RevenueTriggerRecord.objects.get(pk=self.pk)
                if self.status == 'canceled':
                    raise ValidationError(_('该事件已生成有效应收明细，禁止直接取消。必须先作废或冲销对应账单。'))
                for field in ('event_code', 'actual_trigger_date', 'event_amount'):
                    if getattr(self, field) != getattr(original, field):
                        raise ValidationError(_(f'该事件已出账，禁止修改身份及金额字段：{field}。'))

        # 额度强管控校验
        if self.billing_rule_id:
            rule = self.billing_rule
            cap = rule.total_cap_amount
            if cap and cap > Decimal('0'):
                this_amount = self.event_amount
                if this_amount is None:
                    if self.event_percentage and rule.unit_price and rule.quantity:
                        base = rule.unit_price * rule.quantity
                        this_amount = (base * self.event_percentage / Decimal('100')).quantize(Decimal('0.01'))
                    elif rule.fixed_amount:
                        this_amount = rule.fixed_amount
                    elif rule.unit_price and rule.quantity:
                        this_amount = rule.unit_price * rule.quantity
                    else:
                        this_amount = Decimal('0')

                # 统计其他已消耗、已确认、已预计金额
                from netbox_contract.models import RevenueReceivableLine
                billed_sum = RevenueReceivableLine.objects.filter(
                    billing_rule=rule,
                    status='active',
                ).exclude(trigger_record=self).aggregate(total=models.Sum('amount'))['total'] or Decimal('0')

                other_confirmed_and_estimated = RevenueTriggerRecord.objects.filter(
                    billing_rule=rule,
                    status__in=['confirmed', 'pending'],
                ).exclude(pk=self.pk).exclude(
                    receivable_lines__status='active',
                ).aggregate(total=models.Sum('event_amount'))['total'] or Decimal('0')

                if billed_sum + other_confirmed_and_estimated + (this_amount or Decimal('0')) > cap:
                    avail = max(Decimal('0'), cap - billed_sum - other_confirmed_and_estimated)
                    raise ValidationError(_(f'事件金额 ({this_amount}) 超出计费规则总限额 ({cap})。当前最大可用额度为 {avail} 元。'))

    def __str__(self):
        return f'{self.billing_rule} [{self.event_code}] {self.get_trigger_event_display()}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuetriggerrecord', args=[self.pk])


class RevenueAdjustmentRecord(ContractBaseModel):
    receivable_line = models.ForeignKey(
        'RevenueReceivableLine',
        on_delete=models.PROTECT,
        related_name='adjustment_records',
        verbose_name=_('应收明细'),
    )
    adjustment_type = models.CharField(max_length=50, choices=RevenueAdjustmentTypeChoices, verbose_name=_('调整类型'))
    adjustment_date = models.DateField(verbose_name=_('调整日期'))
    amount = models.DecimalField(max_digits=14, decimal_places=2, verbose_name=_('调整金额'))
    reason = models.TextField(verbose_name=_('调整原因'))
    source_system = models.CharField(max_length=50, choices=RevenueSourceSystemChoices, blank=True, default='manual', verbose_name=_('来源系统'))
    external_id = models.CharField(max_length=100, blank=True, verbose_name=_('外部标识'))
    status = models.CharField(max_length=50, choices=RevenueAdjustmentStatusChoices, default='draft', verbose_name=_('状态'))

    class Meta:
        ordering = ('-adjustment_date', '-created')
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0) | models.Q(amount__lt=0),
                name='revenue_adjustment_nonzero',
            ),
        ]
        verbose_name = _('收入应收调整记录')
        verbose_name_plural = _('收入应收调整记录')

    def clean(self):
        super().clean()
        if not self.receivable_line_id:
            raise ValidationError(_('调整记录必须关联具体的应收明细。'))
        if self.amount == 0:
            raise ValidationError(_('调整金额不能为零。'))

    def __str__(self):
        return f'{self.receivable_line} {self.get_adjustment_type_display()} {self.amount}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenueadjustmentrecord', args=[self.pk])"""

content = content.replace(old_plans_and_records.replace('\n', '\r\n'), new_plans_and_records.replace('\n', '\r\n'))
content = content.replace(old_plans_and_records, new_plans_and_records)

# 4. 替换 RevenueReceivableLine
old_line = """class RevenueReceivableLine(ContractBaseModel):
    bill = models.ForeignKey(RevenueReceivableBill, on_delete=models.CASCADE, related_name='lines')
    contract_line = models.ForeignKey(RevenueContractLine, on_delete=models.PROTECT, related_name='receivable_lines')
    billing_rule = models.ForeignKey(RevenueBillingRule, on_delete=models.PROTECT, related_name='receivable_lines')
    receivable_plan = models.ForeignKey(
        RevenueReceivablePlan,
        on_delete=models.PROTECT,
        related_name='receivable_lines',
        blank=True,
        null=True,
    )
    start_date = models.DateField()
    end_date = models.DateField()
    receivable_date = models.DateField(blank=True, null=True)
    due_date = models.DateField(blank=True, null=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    adjusted_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    net_amount = models.DecimalField(max_digits=14, decimal_places=2)
    risk_status = models.CharField(max_length=50, choices=RevenueRiskStatusChoices)
    idempotent_key = models.CharField(max_length=255, unique=True)

    class Meta:
        ordering = ('bill', 'start_date')
        verbose_name = _('收入应收明细')
        verbose_name_plural = _('收入应收明细')

    def clean(self):
        super().clean()
        if self.receivable_date and self.due_date and self.due_date < self.receivable_date:
            raise ValidationError(_('应收明细到期日不能早于应收形成日。'))
        if self.net_amount != self.amount + self.adjusted_amount:
            raise ValidationError(_('应收明细净额必须等于原始金额加修正金额。'))
        if self.receivable_plan_id:
            if self.receivable_plan.contract_line_id != self.contract_line_id:
                raise ValidationError(_('应收明细的应收计划必须属于所选合同项。'))
            if self.receivable_plan.billing_rule_id != self.billing_rule_id:
                raise ValidationError(_('应收明细的应收计划必须属于所选计费规则。'))
            if self.receivable_plan.contract_id != self.bill.contract_id:
                raise ValidationError(_('应收明细的应收计划与应收账单必须属于同一合同。'))

    def __str__(self):
        return f'{self.bill.bill_code} {self.start_date} - {self.end_date}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuereceivableline', args=[self.pk])"""

new_line = """class RevenueReceivableLine(ContractBaseModel):
    bill = models.ForeignKey(RevenueReceivableBill, on_delete=models.CASCADE, related_name='lines', verbose_name=_('应收账单'))
    contract_line = models.ForeignKey(RevenueContractLine, on_delete=models.PROTECT, related_name='receivable_lines', verbose_name=_('合同项'))
    billing_rule = models.ForeignKey(RevenueBillingRule, on_delete=models.PROTECT, related_name='receivable_lines', verbose_name=_('计费规则'))
    trigger_record = models.ForeignKey(
        'RevenueTriggerRecord',
        on_delete=models.SET_NULL,
        related_name='receivable_lines',
        blank=True,
        null=True,
        verbose_name=_('触发记录'),
    )
    status = models.CharField(
        max_length=50,
        choices=RevenueLineStatusActiveChoices,
        default='active',
        verbose_name=_('出账状态'),
    )
    canonical_period = models.CharField(max_length=50, blank=True, default='', verbose_name=_('服务账期'))
    start_date = models.DateField(verbose_name=_('计费开始日'))
    end_date = models.DateField(verbose_name=_('计费截止日'))
    receivable_date = models.DateField(blank=True, null=True, verbose_name=_('应收日期'))
    due_date = models.DateField(blank=True, null=True, verbose_name=_('到期日期'))
    amount = models.DecimalField(max_digits=14, decimal_places=2, verbose_name=_('原始金额/额度消耗'))
    adjusted_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name=_('调整金额'))
    net_amount = models.DecimalField(max_digits=14, decimal_places=2, verbose_name=_('应收净额'))
    risk_status = models.CharField(max_length=50, choices=RevenueRiskStatusChoices, default='normal', verbose_name=_('风险状态'))
    idempotent_key = models.CharField(max_length=255, verbose_name=_('幂等批次标识'))
    calculation_snapshot = models.JSONField(default=dict, blank=True, verbose_name=_('计算依据快照'))

    class Meta:
        ordering = ('bill', 'start_date')
        constraints = [
            models.UniqueConstraint(
                fields=['idempotent_key'],
                condition=models.Q(status='active'),
                name='unique_active_receivable_line_idempotent_key',
            ),
        ]
        verbose_name = _('收入应收明细')
        verbose_name_plural = _('收入应收明细')

    def clean(self):
        super().clean()
        if self.receivable_date and self.due_date and self.due_date < self.receivable_date:
            raise ValidationError(_('应收明细到期日不能早于应收形成日。'))
        if self.net_amount != self.amount + self.adjusted_amount:
            raise ValidationError(_('应收明细净额必须等于原始金额加修正金额。'))
        if self.billing_rule_id and self.contract_line_id:
            if self.billing_rule.contract_line_id != self.contract_line_id:
                raise ValidationError(_('应收明细的计费规则必须属于所选合同项。'))

    def __str__(self):
        return f'{self.bill.bill_code} {self.start_date} - {self.end_date}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuereceivableline', args=[self.pk])"""

content = content.replace(old_line.replace('\n', '\r\n'), new_line.replace('\n', '\r\n'))
content = content.replace(old_line, new_line)

with open('netbox_contract/models.py', 'w', encoding='utf-8', newline='\r\n') as f:
    f.write(content)

print("Updated models.py successfully.")
