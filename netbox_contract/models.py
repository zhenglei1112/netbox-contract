import datetime
from datetime import timedelta
from decimal import Decimal

from django.core.validators import MinValueValidator

from dcim.choices import DeviceStatusChoices, SiteStatusChoices
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from netbox.choices import ColorChoices
from netbox.models import NetBoxModel
from netbox.models.features import ContactsMixin
from utilities.choices import ChoiceSet
from utilities.fields import ColorField
from virtualization.choices import VirtualMachineStatusChoices

from .services.revenue_pricing import AMOUNT_METHOD_CHOICES, PRICING_CHOICES, line_amount
from .validators import validate_pdf_attachment
from .framework_pricing import PROFILE_CHOICES, pricing_profile, validate_framework_pricing, validate_contract_pricing

User = get_user_model()


class StatusChoices(ChoiceSet):
    key = 'Contract.status'

    STATUS_ACTIVE = 'active'
    STATUS_CANCELED = 'canceled'

    CHOICES = [
        (STATUS_ACTIVE, 'Active', 'green'),
        (STATUS_CANCELED, 'Canceled', 'red'),
    ]


class AccountingDimensionStatusChoices(ChoiceSet):
    key = 'AccountingDimension.status'

    STATUS_ACTIVE = 'active'
    STATUS_INACTIVE = 'inactive'

    CHOICES = [
        (STATUS_ACTIVE, _('Active1'), 'green'),
        (STATUS_INACTIVE, _('Inactive1'), 'red'),
    ]


class InternalEntityChoices(ChoiceSet):
    key = 'Contract.internal_party'

    ENTITY = 'Default entity'
    GENERAL_AFFAIRS = 'general-affairs'

    CHOICES = [
        (ENTITY, 'Default entity', 'green'),
        (GENERAL_AFFAIRS, '综合部', 'blue'),
    ]


class CurrencyChoices(ChoiceSet):
    key = 'Contract.currency'
    CURRENCY_USD = 'usd'

    CHOICES = [
        (CURRENCY_USD, 'USD'),
        ('eur', 'EUR'),
        ('chf', 'CHF'),
    ]


class InvoiceStatusChoices(ChoiceSet):
    key = 'Invoice.status'

    STATUS_DRAFT = 'draft'
    STATUS_POSTED = 'posted'
    STATUS_CANCELED = 'canceled'

    CHOICES = [
        (STATUS_DRAFT, 'Draft', 'yellow'),
        (STATUS_POSTED, 'Posted', 'green'),
        (STATUS_CANCELED, 'Canceled', 'red'),
    ]


CURRENCY_DEFAULT = CurrencyChoices.CHOICES[0][0]


class ContractBaseModel(NetBoxModel):
    """Normalize aware datetime fields before NetBox captures audit snapshots."""

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        for field in self._meta.fields:
            if isinstance(field, models.DateTimeField):
                value = getattr(self, field.name)
                if isinstance(value, datetime.datetime) and timezone.is_aware(value):
                    setattr(self, field.name, value.astimezone(datetime.timezone.utc))
        from .services.revenue_pricing_state import GUARDED_MODELS, save_guarded
        if type(self).__name__ in ('RevenueReceivableLine', 'RevenueReceivableBill') and kwargs.get('update_fields'):
            kwargs['update_fields'] = set(kwargs['update_fields']) | {'net_amount'}
        if type(self).__name__ in GUARDED_MODELS:
            return save_guarded(self, lambda: super(ContractBaseModel, self).save(*args, **kwargs))
        return super().save(*args, **kwargs)


class ContractType(ContractBaseModel):
    name = models.CharField(max_length=100, unique=True, verbose_name=_('name'))
    description = models.TextField(blank=True, verbose_name=_('description'))
    color = ColorField(default=ColorChoices.COLOR_GREY, verbose_name=_('color'))
    maintenance_pricing_mode = models.CharField(
        max_length=16, default='auto', choices=PROFILE_CHOICES, verbose_name='维护收费界面',
    )

    class Meta:
        ordering = ('name',)
        verbose_name = _('contract type')
        verbose_name_plural = _('contract types')

    def __str__(self):
        return self.name

    def get_color(self):
        return self.color

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:contracttype', args=[self.pk])


class AccountingDimension(ContractBaseModel):
    name = models.CharField(
        max_length=20,
        verbose_name=_('dimension name'),
        help_text=_('Accounting dimension name. Ex: Department, Location, etc.'),
    )
    value = models.CharField(max_length=20, verbose_name=_('value'))
    status = models.CharField(
        max_length=50,
        choices=AccountingDimensionStatusChoices,
        default=StatusChoices.STATUS_ACTIVE,
        verbose_name=_('status'),
    )
    comments = models.TextField(blank=True, verbose_name=_('comments'))

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:accountingdimension', args=[self.pk])

    @property
    def dimension(self):
        return ''.join([self.name, ':', self.value])

    def __str__(self):
        return self.dimension

    def get_status_color(self):
        return AccountingDimensionStatusChoices.colors.get(self.status)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['name', 'value'], name='unique_accounting_dimension')]
        ordering = ('name', 'value')
        verbose_name = _('accounting dimension')
        verbose_name_plural = _('accounting dimensions')


class ServiceProvider(ContactsMixin, ContractBaseModel):
    name = models.CharField(max_length=100, verbose_name=_('name'))
    slug = models.SlugField(max_length=100, unique=True, verbose_name=_('slug'))
    portal_url = models.URLField(blank=True, verbose_name=_('portal URL'))
    comments = models.TextField(blank=True, verbose_name=_('comments'))

    class Meta:
        ordering = ('name',)
        verbose_name = _('service provider')
        verbose_name_plural = _('service providers')

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:serviceprovider', args=[self.pk])


class ContractAssignment(ContractBaseModel):
    content_type = models.ForeignKey(to=ContentType, on_delete=models.CASCADE, verbose_name=_('content type'))
    object_id = models.PositiveBigIntegerField(verbose_name=_('object ID'))
    content_object = GenericForeignKey(ct_field='content_type', fk_field='object_id')
    contract = models.ForeignKey(
        to='Contract',
        on_delete=models.CASCADE,
        related_name='assignments',
        verbose_name=_('contract'),
    )
    clone_fields = ('content_type', 'object_id', 'contract')

    class Meta:
        ordering = ('contract',)
        indexes = [
            models.Index(fields=['content_type', 'object_id']),
        ]
        verbose_name = _('contract assignment')
        verbose_name_plural = _('contract assignments')

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:contractassignment', args=[self.pk])

    def get_contract__status_color(self):
        return StatusChoices.colors.get(self.contract.status)

    def get_content_object__status_color(self):
        STATUS_MAPPING = {
            'virtualmachine': VirtualMachineStatusChoices.colors,
            'device': DeviceStatusChoices.colors,
            'site': SiteStatusChoices.colors,
        }
        status_colors = STATUS_MAPPING.get(self.content_type.model, StatusChoices.colors)
        return status_colors.get(self.content_object.status)


def get_default_external_party_type():
    try:
        from django.contrib.contenttypes.models import ContentType
        return ContentType.objects.get_for_model(ServiceProvider).pk
    except Exception:
        return None


class Contract(ContactsMixin, ContractBaseModel):
    name = models.CharField(max_length=100, verbose_name=_('name'))
    number = models.CharField(max_length=100, blank=True, null=True, verbose_name=_('number'))
    maintenance_pricing = models.JSONField(
        default=dict, blank=True, verbose_name='维护收费标准', validators=[validate_framework_pricing],
    )
    contract_type = models.ForeignKey(
        to='netbox_contract.ContractType',
        on_delete=models.PROTECT,
        related_name='contracts',
        blank=True,
        null=True,
        verbose_name=_('contract type'),
    )
    external_party_object_type = models.ForeignKey(
        to=ContentType,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        default=get_default_external_party_type,
        verbose_name=_('external party object type'),
    )
    external_party_object_id = models.PositiveBigIntegerField(
        blank=True, null=True, verbose_name=_('external party object ID')
    )
    external_party_object = GenericForeignKey(
        ct_field='external_party_object_type', fk_field='external_party_object_id'
    )
    external_party_object.editable = True
    external_reference = models.CharField(max_length=100, blank=True, null=True, verbose_name=_('external reference'))
    internal_party = models.CharField(max_length=50, choices=InternalEntityChoices, verbose_name=_('internal party'))
    tenant = models.ForeignKey(
        to='tenancy.Tenant',
        on_delete=models.PROTECT,
        related_name='contracts',
        blank=True,
        null=True,
        verbose_name=_('tenant'),
    )
    status = models.CharField(
        max_length=50,
        choices=StatusChoices,
        default=StatusChoices.STATUS_ACTIVE,
        verbose_name=_('status'),
    )
    start_date = models.DateField(blank=True, null=True, verbose_name=_('start date'))
    end_date = models.DateField(blank=True, null=True, verbose_name=_('end date'))
    initial_term = models.IntegerField(
        help_text=_('In month'),
        default=12,
        blank=True,
        null=True,
        verbose_name=_('initial term'),
    )
    renewal_term = models.IntegerField(
        help_text=_('In month'),
        default=12,
        blank=True,
        null=True,
        verbose_name=_('renewal term'),
    )
    notice_period = models.IntegerField(
        help_text=_('Contract notice period. Default to 90 days'),
        default=90,
        verbose_name=_('notice period'),
    )
    currency = models.CharField(
        max_length=3,
        choices=CurrencyChoices,
        default=CURRENCY_DEFAULT,
        verbose_name=_('currency'),
    )
    yrc = models.DecimalField(
        verbose_name=_('yearly recuring cost'),
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
        help_text=_('Use either this field of the monthly recuring cost field'),
    )
    mrc = models.DecimalField(
        verbose_name=_('monthly recuring cost'),
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
    )
    nrc = models.DecimalField(verbose_name=_('none recuring cost'), default=0, max_digits=10, decimal_places=2)
    invoice_frequency = models.IntegerField(
        help_text=_('The frequency of invoices in month'),
        default=1,
        verbose_name=_('invoice frequency'),
    )
    documents = models.URLField(
        blank=True,
        verbose_name=_('documents'),
        help_text=_('URL to the contract documents'),
    )
    comments = models.TextField(blank=True, verbose_name=_('comments'))
    compliance_manager = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        related_name='compliance_managed_contracts',
        null=True,
        blank=True,
        verbose_name=_('Compliance Manager'),
        help_text=_('compliance manager'),
    )
    parent = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        related_name='childs',
        null=True,
        blank=True,
        verbose_name=_('parent'),
    )

    def clean(self):
        super().clean()
        try:
            self.maintenance_pricing = validate_contract_pricing(self.maintenance_pricing, self.contract_type)
        except ValidationError as exc:
            raise ValidationError({'maintenance_pricing': exc.messages}) from exc

    @property
    def maintenance_pricing_profile(self):
        return pricing_profile(self.contract_type)

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:contract', args=[self.pk])

    def get_status_color(self):
        return StatusChoices.colors.get(self.status)

    class Meta:
        ordering = ('-created',)
        indexes = [
            models.Index(fields=['external_party_object_type', 'external_party_object_id']),
        ]
        verbose_name = _('contract')
        verbose_name_plural = _('contracts')

    @property
    def notice_date(self):
        if self.end_date:
            return self.end_date - timedelta(days=self.notice_period)
        return None

    @property
    def current_pay_until(self):
        latest_invoice = self.invoices.filter(period_end__isnull=False).order_by('-period_end').first()
        if latest_invoice:
            return latest_invoice.period_end
        return None

    def __str__(self):
        if self.number:
            return f"{self.name}-{self.number}"
        return self.name


class Invoice(ContractBaseModel):
    number = models.CharField(max_length=100, verbose_name=_('number'))
    template = models.BooleanField(
        blank=True,
        null=True,
        default=False,
        verbose_name=_('template'),
        help_text=_('Wether this invoice is a template or not'),
    )
    status = models.CharField(
        max_length=50,
        choices=InvoiceStatusChoices,
        default=InvoiceStatusChoices.STATUS_POSTED,
        verbose_name=_('status'),
    )
    date = models.DateField(blank=True, null=True, verbose_name=_('date'))
    contracts = models.ManyToManyField(Contract, related_name='invoices', blank=True, verbose_name=_('contracts'))
    period_start = models.DateField(blank=True, null=True, verbose_name=_('period start'))
    period_end = models.DateField(blank=True, null=True, verbose_name=_('period end'))
    currency = models.CharField(
        max_length=3,
        choices=CurrencyChoices,
        default=CURRENCY_DEFAULT,
        verbose_name=_('currency'),
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2, verbose_name=_('amount'))
    documents = models.URLField(
        blank=True,
        verbose_name=_('documents'),
        help_text=_('URL to the contract documents'),
    )
    comments = models.TextField(blank=True, verbose_name=_('comments'))

    class Meta:
        ordering = ('-period_start',)
        verbose_name = _('invoice')
        verbose_name_plural = _('invoices')

    def clean(self):
        super().clean()
        from .services.payment_orders import validate_payment_submission
        validate_payment_submission(self)

    def __str__(self):
        return self.number

    def get_status_color(self):
        return InvoiceStatusChoices.colors.get(self.status)

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:invoice', args=[self.pk])

    @property
    def total_invoicelines_amount(self):
        """
        Calculates the total amount for all related InvoiceLines.
        """
        return sum(invoiceline.amount for invoiceline in self.invoicelines.all())


class InvoiceLine(ContractBaseModel):
    invoice = models.ForeignKey(
        to='Invoice',
        on_delete=models.CASCADE,
        related_name='invoicelines',
        verbose_name=_('invoice'),
    )
    currency = models.CharField(
        max_length=3,
        choices=CurrencyChoices,
        default=CURRENCY_DEFAULT,
        verbose_name=_('currency'),
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2, verbose_name=_('amount'))
    accounting_dimensions = models.ManyToManyField(
        AccountingDimension, blank=True, verbose_name=_('accounting dimensions')
    )
    comments = models.TextField(blank=True, verbose_name=_('comments'))

    class Meta:
        ordering = ('invoice',)
        verbose_name = _('invoice line')
        verbose_name_plural = _('invoice lines')

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:invoiceline', args=[self.pk])

    def clean(self):
        super().clean()
        # Check that the sum of the invoice line amount is not greater the invoice amount
        amount = self.amount
        invoice = self.invoice
        is_new = not bool(self.pk)
        if is_new:
            if amount > (invoice.amount - invoice.total_invoicelines_amount):
                raise ValidationError('Sum of invoice line amount greater than invoice amount')
        else:
            previous_amount = self.__class__.objects.get(pk=self.pk).amount
            if amount > (invoice.amount - invoice.total_invoicelines_amount + previous_amount):
                raise ValidationError('Sum of invoice line amount greater than invoice amount')

class RevenueCustomerTypeChoices(ChoiceSet):
    key = 'RevenueCustomer.customer_type'
    CHOICES = [
        ('operator', _('运营商'), 'blue'),
        ('enterprise', _('政企客户'), 'green'),
        ('integrator', _('集成商'), 'purple'),
        ('internal', _('内部客户'), 'grey'),
    ]


class RevenueProjectTypeChoices(ChoiceSet):
    key = 'RevenueProject.project_type'
    CHOICES = [
        ('fiber', _('光纤'), 'blue'),
        ('circuit', _('电路'), 'cyan'),
        ('idc', _('机房'), 'purple'),
        ('rack', _('机柜'), 'orange'),
        ('pipe', _('管道'), 'brown'),
        ('composite', _('综合项目'), 'grey'),
    ]


class RevenueProjectStatusChoices(ChoiceSet):
    key = 'RevenueProject.status'
    CHOICES = [
        ('pending', _('待启动'), 'grey'),
        ('in_progress', _('进行中'), 'green'),
        ('suspended', _('暂停'), 'orange'),
        ('completed', _('已完成'), 'blue'),
        ('terminated', _('已终止'), 'red'),
    ]


class RevenueContractTypeChoices(ChoiceSet):
    key = 'RevenueContract.contract_type'
    CHOICES = [
        ('milestone', _('阶段性'), 'blue'),
        ('recurring', _('周期性'), 'green'),
        ('framework', _('框架'), 'purple'),
        ('order', _('订单'), 'cyan'),
        ('hybrid', _('混合'), 'orange'),
    ]


class RevenueContractStatusChoices(ChoiceSet):
    key = 'RevenueContract.status'
    CHOICES = [
        ('draft', _('草稿'), 'grey'),
        ('approving', _('审批中'), 'yellow'),
        ('effective', _('生效'), 'green'),
        ('changing', _('变更中'), 'orange'),
        ('suspended', _('暂停'), 'orange'),
        ('terminated', _('终止'), 'red'),
        ('archived', _('归档'), 'grey'),
    ]


class RevenueOrderStatusChoices(ChoiceSet):
    key = 'RevenueOrder.status'
    CHOICES = [
        ('draft', _('草稿'), 'grey'),
        ('not_started', _('未开始'), 'blue'),
        ('executing', _('执行中'), 'cyan'),
        ('completed', _('已完成'), 'green'),
        ('suspended', _('暂停'), 'orange'),
        ('cancelled', _('已取消'), 'red'),
    ]

class RevenueVersionTypeChoices(ChoiceSet):
    key = 'RevenueContractVersion.change_type'
    CHOICES = [
        ('original', _('原始合同'), 'green'),
        ('supplement', _('补充协议'), 'blue'),
        ('repricing', _('调价'), 'orange'),
        ('extension', _('延期'), 'purple'),
        ('termination', _('终止'), 'red'),
    ]


class RevenueApprovalStatusChoices(ChoiceSet):
    key = 'Revenue.approval_status'
    CHOICES = [
        ('draft', _('草稿'), 'grey'),
        ('pending', _('待处理'), 'yellow'),
        ('effective', _('生效'), 'green'),
        ('approved', _('已审批'), 'green'),
        ('rejected', _('已驳回'), 'red'),
    ]


class RevenueLineStatusChoices(ChoiceSet):
    key = 'RevenueContractLine.status'
    CHOICES = [
        ('draft', _('草稿'), 'grey'),
        ('active', _('有效'), 'green'),
        ('suspended', _('暂停'), 'orange'),
        ('terminated', _('终止'), 'red'),
    ]


class RevenueProductCategoryChoices(ChoiceSet):
    key = 'RevenueContractLine.product_category'
    CHOICES = [
        ('fiber', _('光纤'), 'blue'),
        ('circuit', _('电路'), 'cyan'),
        ('idc_space', _('机房空间'), 'purple'),
        ('rack', _('机柜'), 'orange'),
        ('pipe', _('管道'), 'brown'),
        ('construction', _('工程建设'), 'yellow'),
        ('maintenance', _('运维服务'), 'green'),
        ('other', _('其他'), 'grey'),
    ]


class RevenueBillingRuleTypeChoices(ChoiceSet):
    key = 'RevenueBillingRule.rule_type'
    CHOICES = [
        ('milestone', _('阶段性'), 'blue'),
        ('recurring', _('周期性'), 'green'),
        ('one_time', _('一次性'), 'purple'),
    ]




class RevenueBillingCycleChoices(ChoiceSet):
    key = 'RevenueBillingRule.billing_cycle'
    CHOICES = [
        ('month', _('\u6708\u5ea6'), 'blue'),
        ('quarter', _('\u5b63\u5ea6'), 'purple'),
        ('year', _('\u5e74\u5ea6'), 'green'),
    ]


class RevenueBillingCycleModeChoices(ChoiceSet):
    key = 'RevenueBillingRule.billing_cycle_mode'
    CHOICES = [
        ('calendar', _('自然周期'), 'blue'),
        ('anniversary', _('服务起始日滚动（对日）'), 'purple'),
    ]


class RevenueBillingDirectionChoices(ChoiceSet):
    key = 'RevenueBillingRule.billing_direction'
    CHOICES = [
        ('postpay', _('\u540e\u4ed8'), 'green'),
        ('prepay', _('\u9884\u4ed8'), 'blue'),
    ]


class RevenueProrationRuleChoices(ChoiceSet):
    key = 'RevenueBillingRule.proration_rule'
    CHOICES = [
        ('actual_days', _('\u6309\u5b9e\u9645\u5929\u6570'), 'blue'),
        ('full_month', _('\u6309\u6574\u6708'), 'green'),
        ('none', _('\u4e0d\u6298\u7b97'), 'grey'),
    ]


class RevenueRoundingPrecisionChoices(ChoiceSet):
    key = 'RevenueBillingRule.rounding_precision'
    CHOICES = [
        ('0', _('\u4fdd\u75590\u4f4d'), 'grey'),
        ('1', _('\u4fdd\u75591\u4f4d'), 'blue'),
        ('2', _('\u4fdd\u75592\u4f4d'), 'green'),
    ]




class RevenueLineStatusActiveChoices(ChoiceSet):
    key = 'RevenueReceivableLine.status'
    CHOICES = [
        ('active', _('有效'), 'green'),
        ('canceled', _('已作废'), 'red'),
    ]







class RevenueConfirmStatusChoices(ChoiceSet):
    key = 'RevenueReceivableBill.confirm_status'
    CHOICES = [
        ('draft', _('草稿'), 'grey'),
        ('confirmed', _('已确认'), 'green'),
        ('canceled', _('已作废'), 'red'),
    ]


class RevenueInvoiceStatusChoices(ChoiceSet):
    key = 'RevenueReceivableBill.invoice_status'
    CHOICES = [
        ('uninvoiced', _('未开票'), 'grey'),
        ('partially_invoiced', _('部分开票'), 'yellow'),
        ('fully_invoiced', _('已开票'), 'green'),
    ]


class RevenueReceiptStatusChoices(ChoiceSet):
    key = 'RevenueReceivableBill.receipt_status'
    CHOICES = [
        ('unpaid', _('未回款'), 'grey'),
        ('partially_paid', _('部分回款'), 'yellow'),
        ('fully_paid', _('已结清'), 'green'),
    ]


class RevenueAgeingStatusChoices(ChoiceSet):
    key = 'RevenueReceivableBill.ageing_status'
    CHOICES = [
        ('not_due', _('未到期'), 'green'),
        ('overdue', _('已逾期'), 'red'),
    ]


class RevenueRiskStatusChoices(ChoiceSet):
    key = 'RevenueReceivableBill.risk_status'
    CHOICES = [
        ('normal', _('正常'), 'green'),
        ('waived', _('已减免'), 'blue'),
        ('bad_debt', _('坏账'), 'red'),
    ]


class RevenueCoordinationStatusChoices(ChoiceSet):
    key = 'RevenueReceivableBill.coordination_status'
    CHOICES = [
        ('pending', _('待协调/跟进中'), 'grey'),
        ('ready', _('已协调·可回款'), 'green'),
        ('disputed', _('客户争议/挂起'), 'red'),
    ]


class RevenueActiveStatusChoices(ChoiceSet):
    key = 'Revenue.active_status'
    CHOICES = [
        ('active', _('有效'), 'green'),
        ('canceled', _('已作废'), 'red'),
    ]


class RevenueMappingStatusChoices(ChoiceSet):
    key = 'RevenueInvoiceMapping.status'
    CHOICES = [
        ('active', _('有效'), 'green'),
        ('unmapped', _('已解绑'), 'grey'),
    ]


class RevenueReceiptMatchStatusChoices(ChoiceSet):
    key = 'RevenueReceipt.status'
    CHOICES = [
        ('unmatched', _('待匹配'), 'grey'),
        ('partially_allocated', _('部分分配'), 'yellow'),
        ('fully_allocated', _('已分配'), 'green'),
    ]


class RevenueReceiptAllocationTypeChoices(ChoiceSet):
    key = 'RevenueReceiptAllocation.allocation_type'
    CHOICES = [
        ('direct_receipt', _('正常回收'), 'green'),
    ]



class RevenueSourceSystemChoices(ChoiceSet):
    key = 'Revenue.source_system'
    CHOICES = [
        ('SAMPLE_DATA', _('\u6837\u4f8b\u6570\u636e'), 'grey'),
        ('REVENUE_SYS', _('\u6536\u5165\u7cfb\u7edf'), 'green'),
        ('BANK_FLOW', _('\u94f6\u884c\u6d41\u6c34'), 'blue'),
    ]


class RevenueBillingChangeTriggerChoices(ChoiceSet):
    key = 'RevenueBillingSegment.change_trigger'
    CHOICES = [
        ('normal', _('\u6b63\u5e38\u8ba1\u8d39'), 'green'),
        ('contract_change', _('\u5408\u540c\u53d8\u66f4'), 'orange'),
        ('price_change', _('\u4ef7\u683c\u8c03\u6574'), 'blue'),
    ]


class RevenueSyncEntityTypeChoices(ChoiceSet):
    key = 'RevenueSyncLog.entity_type'
    CHOICES = [
        ('RevenueCustomer', _('\u5ba2\u6237'), 'blue'),
        ('RevenueProject', _('\u9879\u76ee'), 'cyan'),
        ('RevenueContract', _('\u6536\u5165\u5408\u540c'), 'green'),
        ('RevenueContractVersion', _('\u5408\u540c\u7248\u672c'), 'purple'),
        ('RevenueContractLine', _('\u5408\u540c\u9879'), 'purple'),
        ('RevenueBillingRule', _('\u8ba1\u8d39\u89c4\u5219'), 'orange'),
        ('RevenueReceivableBill', _('\u5e94\u6536\u8d26\u5355'), 'yellow'),
        ('RevenueReceivableLine', _('\u5e94\u6536\u660e\u7ec6'), 'yellow'),
        ('RevenueInvoice', _('\u53d1\u7968'), 'blue'),
        ('RevenueInvoiceLine', _('\u53d1\u7968\u660e\u7ec6'), 'blue'),
        ('RevenueInvoiceMapping', _('\u53d1\u7968\u6620\u5c04'), 'blue'),
        ('RevenueReceipt', _('\u56de\u6b3e'), 'green'),
        ('RevenueReceiptAllocation', _('\u56de\u6b3e\u5206\u914d'), 'green'),
    ]


class RevenueSyncStatusChoices(ChoiceSet):
    key = 'RevenueSyncLog.sync_status'
    CHOICES = [
        ('pending', _('待处理'), 'yellow'),
        ('synced', _('已同步'), 'green'),
        ('failed', _('失败'), 'red'),
        ('success', _('成功'), 'green'),
    ]


class RevenueCustomer(ContractBaseModel):
    name = models.CharField(max_length=200, unique=True, verbose_name=_('名称'))
    short_name = models.CharField(max_length=100, blank=True, verbose_name=_('简称'))
    usci = models.CharField(max_length=32, unique=True, verbose_name=_('统一社会信用代码'))
    finance_code = models.CharField(max_length=100, blank=True, verbose_name=_('财务系统编码'))
    eip_code = models.CharField(max_length=100, blank=True, verbose_name=_('EIP系统编码'))
    customer_type = models.CharField(max_length=50, choices=RevenueCustomerTypeChoices, verbose_name=_('客户类型'))
    sales_owner = models.CharField(max_length=100, verbose_name=_('销售负责人'))
    business_owner = models.CharField(max_length=100, verbose_name=_('商务负责人'))
    is_risk = models.BooleanField(default=False, verbose_name=_('风险客户'))
    address_phone = models.CharField(max_length=255, blank=True, verbose_name=_('地址与电话'))
    bank_account = models.CharField(max_length=255, blank=True, verbose_name=_('开户行及账号'))

    class Meta:
        ordering = ('name',)
        verbose_name = _('收入客户')
        verbose_name_plural = _('收入客户')

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuecustomer', args=[self.pk])


class RevenueProject(ContractBaseModel):
    name = models.CharField(max_length=200, verbose_name=_('名称'))
    customer = models.ForeignKey(RevenueCustomer, on_delete=models.PROTECT, related_name='revenue_projects')
    project_manager = models.CharField(max_length=100, verbose_name=_('项目经理'))
    sales_owner = models.CharField(max_length=100, verbose_name=_('销售负责人'))
    business_owner = models.CharField(max_length=100, verbose_name=_('商务负责人'))
    project_type = models.CharField(max_length=50, choices=RevenueProjectTypeChoices, verbose_name=_('项目类型'))
    status = models.CharField(max_length=50, choices=RevenueProjectStatusChoices, verbose_name=_('状态'))

    @property
    def accumulated_receivable(self):
        from .services.revenue_project_totals import project_total
        return project_total(self, 'accumulated_receivable')

    @property
    def accumulated_invoice(self):
        from .services.revenue_project_totals import project_total
        return project_total(self, 'accumulated_invoice')

    @property
    def accumulated_receipt(self):
        from .services.revenue_project_totals import project_total
        return project_total(self, 'accumulated_receipt')

    class Meta:
        ordering = ('name',)
        constraints = [models.UniqueConstraint(fields=['customer', 'name'], name='unique_revenue_project_customer_name')]
        verbose_name = _('收入项目')
        verbose_name_plural = _('收入项目')

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenueproject', args=[self.pk])


class RevenueContract(ContractBaseModel):
    contract_code = models.CharField(max_length=100, unique=True, verbose_name=_('合同编号'))
    name = models.CharField(max_length=200, verbose_name=_('名称'))
    customer = models.ForeignKey(RevenueCustomer, on_delete=models.PROTECT, related_name='revenue_contracts')
    contract_type = models.CharField(max_length=50, choices=RevenueContractTypeChoices)
    projects = models.ManyToManyField(RevenueProject, through='RevenueContractProject', related_name='revenue_contracts')
    our_party = models.CharField(max_length=200)
    customer_party = models.CharField(max_length=200)
    sign_date = models.DateField()
    start_date = models.DateField()
    end_date = models.DateField(blank=True, null=True)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    is_framework = models.BooleanField(default=False)
    status = models.CharField(max_length=50, choices=RevenueContractStatusChoices)
    sales_owner = models.CharField(max_length=100)
    business_owner = models.CharField(max_length=100)
    source_system = models.CharField(max_length=50, choices=RevenueSourceSystemChoices)
    external_id = models.CharField(max_length=100, blank=True)
    sync_status = models.CharField(max_length=50, choices=RevenueSyncStatusChoices, default='pending')
    sync_log = models.TextField(blank=True)

    class Meta:
        ordering = ('-created',)
        verbose_name = _('收入合同')
        verbose_name_plural = _('收入合同')

    def __str__(self):
        return f'{self.name}-{self.contract_code}'

    def save(self, *args, **kwargs):
        if not self._state.adding:
            return super().save(*args, **kwargs)
        from django.db import router
        using = kwargs.get('using') or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            result = super().save(*args, **kwargs)
            RevenueContractVersion.objects.using(using).create(
                contract=self, version_code='初始版本', change_type='original',
                start_date=self.start_date, end_date=self.end_date, status='effective',
            )
        return result

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuecontract', args=[self.pk])

    def get_status_color(self):
        return RevenueContractStatusChoices.colors.get(self.status)


class RevenueContractProject(ContractBaseModel):
    contract = models.ForeignKey(RevenueContract, on_delete=models.CASCADE, related_name='contract_projects')
    project = models.ForeignKey(RevenueProject, on_delete=models.PROTECT, related_name='project_contracts')

    class Meta:
        ordering = ('contract', 'project')
        constraints = [models.UniqueConstraint(fields=['contract', 'project'], name='unique_revenue_contract_project')]
        verbose_name = _('收入合同项目关联')
        verbose_name_plural = _('收入合同项目关联')

    def __str__(self):
        return f'{self.contract} / {self.project}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuecontractproject', args=[self.pk])

class RevenueOrder(ContractBaseModel):
    order_code = models.CharField(max_length=100)
    attachment_name = models.CharField(max_length=255, blank=True, default='', verbose_name=_('附件名称'))
    attachment = models.FileField(
        upload_to='netbox_contract/revenue_orders/%Y/%m/', max_length=255, blank=True,
        validators=[validate_pdf_attachment], verbose_name=_('PDF附件'),
    )
    contract = models.ForeignKey(RevenueContract, on_delete=models.CASCADE, related_name='orders')
    project = models.ForeignKey(RevenueProject, on_delete=models.PROTECT, related_name='revenue_orders')
    name = models.CharField(max_length=200, blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=50, choices=RevenueOrderStatusChoices, default='draft')
    source_system = models.CharField(
        max_length=50,
        choices=RevenueSourceSystemChoices,
        default='REVENUE_SYS',
    )
    external_id = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ('contract', 'project', 'order_code')
        constraints = [
            models.UniqueConstraint(
                fields=['contract', 'project', 'order_code'],
                name='unique_revenue_order_contract_project_code',
            )
        ]
        verbose_name = _('收入订单/开工单')
        verbose_name_plural = _('收入订单/开工单')

    def clean(self):
        super().clean()
        if self.project_id and self.contract_id and self.project.customer_id != self.contract.customer_id:
            raise ValidationError(_('订单项目与合同必须属于同一客户。'))
        if self.amount < 0:
            raise ValidationError(_('订单金额不能为负数。'))
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError(_('订单结束日期不能早于开始日期。'))

    def __str__(self):
        return f'{self.order_code} {self.name}'.strip()

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenueorder', args=[self.pk])

class RevenueContractVersion(ContractBaseModel):
    attachment_name = models.CharField(max_length=255, blank=True, default='', verbose_name=_('附件名称'))
    contract = models.ForeignKey(RevenueContract, on_delete=models.CASCADE, related_name='versions')
    version_code = models.CharField(max_length=50)
    change_type = models.CharField(max_length=50, choices=RevenueVersionTypeChoices)
    start_date = models.DateField()
    end_date = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=50, choices=RevenueApprovalStatusChoices)
    attachment = models.FileField(
        upload_to='netbox_contract/revenue_versions/%Y/%m/', max_length=255, blank=True,
        validators=[validate_pdf_attachment], verbose_name=_('PDF附件'),
        help_text=_('上传此合同版本的 PDF 文件，可在合同详情页预览。'),
    )

    class Meta:
        ordering = ('contract', 'start_date')
        constraints = [
            models.UniqueConstraint(fields=['contract', 'version_code'], name='unique_revenue_contract_version_code'),
            models.UniqueConstraint(fields=['contract'], condition=models.Q(status='effective'), name='unique_effective_revenue_contract_version'),
        ]
        verbose_name = _('收入合同版本')
        verbose_name_plural = _('收入合同版本')

    def __str__(self):
        return f'{self.contract.contract_code} {self.version_code}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuecontractversion', args=[self.pk])


class RevenueContractLine(ContractBaseModel):
    pricing_mode = models.CharField(max_length=20, choices=PRICING_CHOICES, default='unit', verbose_name=_('计价方式'))
    agreed_amount = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True, verbose_name=_('合同项金额'))
    contract = models.ForeignKey(RevenueContract, on_delete=models.CASCADE, related_name='lines')
    contract_version = models.ForeignKey(RevenueContractVersion, on_delete=models.PROTECT, related_name='lines')
    project = models.ForeignKey(RevenueProject, on_delete=models.PROTECT, related_name='contract_lines')
    revenue_order = models.ForeignKey(
        RevenueOrder,
        on_delete=models.PROTECT,
        related_name='contract_lines',
        blank=True,
        null=True,
    )
    product_category = models.CharField(max_length=50, choices=RevenueProductCategoryChoices)
    charge_item = models.CharField(max_length=200, verbose_name=_('合同项名称'))
    unit_price = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True, verbose_name=_('单价'))
    quantity = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True, verbose_name=_('数量'))
    unit = models.CharField(max_length=50, blank=True, verbose_name=_('单位'))
    valid_from = models.DateField()
    valid_to = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=50, choices=RevenueLineStatusChoices)

    class Meta:
        ordering = ('contract', 'charge_item')
        constraints = [models.CheckConstraint(
            condition=(
                models.Q(pricing_mode='fixed', agreed_amount__gt=0, agreed_amount__isnull=False,
                         unit_price__isnull=True, quantity__isnull=True, unit='')
            ) | (
                models.Q(pricing_mode='unit', agreed_amount__isnull=True, unit_price__gte=0,
                         unit_price__isnull=False, quantity__gt=0, quantity__isnull=False) & ~models.Q(unit='')
            ), name='revenue_line_valid_pricing')]
        verbose_name = _('收入合同项')
        verbose_name_plural = _('收入合同项')

    def clean(self):
        super().clean()
        from .services.revenue_pricing_state import validate_instance
        validate_instance(self)
        if self.contract_version_id and self.contract_id and self.contract_version.contract_id != self.contract_id:
            raise ValidationError(_('合同项版本必须属于所选合同。'))
        if self.project_id and self.contract_id and self.project.customer_id != self.contract.customer_id:
            raise ValidationError(_('合同项项目与合同必须属于同一客户。'))
        if self.revenue_order_id:
            if self.revenue_order.contract_id != self.contract_id:
                raise ValidationError(_('合同项订单必须属于所选合同。'))
            if self.revenue_order.project_id != self.project_id:
                raise ValidationError(_('合同项订单必须属于所选项目。'))
        if self.valid_to and self.valid_to < self.valid_from:
            raise ValidationError(_('合同项失效日期不能早于生效日期。'))
        if self.pk:
            old_start = RevenueContractLine.objects.filter(pk=self.pk).values_list('valid_from', flat=True).first()
            if old_start != self.valid_from and self.billing_rules.filter(
                rule_type='recurring', billing_cycle_mode='anniversary', valid_from__isnull=True,
                billing_segments__receivable_line__status='active',
            ).exists():
                raise ValidationError({'valid_from': _('合同项起始日已作为有效出账对日规则的锚点，不可修改。')})

    def __str__(self):
        return f'{self.contract.contract_code} {self.charge_item}'

    @property
    def calculated_amount(self):
        return line_amount(self)

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuecontractline', args=[self.pk])


class RevenueBillingRule(ContractBaseModel):
    receivable_date = models.DateField(blank=True, null=True, verbose_name=_('应收日期'))
    amount_method = models.CharField(max_length=30, choices=AMOUNT_METHOD_CHOICES, default='recurring', verbose_name=_('金额算法'))
    contract_line = models.ForeignKey(RevenueContractLine, on_delete=models.CASCADE, related_name='billing_rules')
    contract_version = models.ForeignKey(RevenueContractVersion, on_delete=models.PROTECT, related_name='billing_rules')
    rule_type = models.CharField(max_length=50, choices=RevenueBillingRuleTypeChoices)
    fixed_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        blank=True,
        null=True,
        verbose_name=_('固定阶段金额'),
    )
    milestone_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        blank=True,
        null=True,
        verbose_name=_('阶段比例%'),
    )
    total_cap_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        blank=True,
        null=True,
        verbose_name=_('阶段总限额'),
    )
    unit_price = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        blank=True,
        null=True,
        verbose_name=_('计费单价'),
    )
    quantity = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        blank=True,
        null=True,
        verbose_name=_('计费数量'),
    )
    valid_from = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('生效起始日'),
    )
    valid_to = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('生效截止日'),
    )
    billing_cycle = models.CharField(max_length=50, choices=RevenueBillingCycleChoices, blank=True)
    billing_cycle_mode = models.CharField(
        max_length=50, choices=RevenueBillingCycleModeChoices, default='calendar',
        verbose_name=_('周期模式'),
    )
    billing_direction = models.CharField(max_length=50, choices=RevenueBillingDirectionChoices, blank=True)
    billing_month_offset = models.IntegerField(
        blank=True,
        null=True,
        verbose_name=_('出账月偏移'),
    )
    bill_generation_day = models.PositiveSmallIntegerField(blank=True, null=True)
    is_month_end = models.BooleanField(
        default=False,
        verbose_name=_('月末出账'),
    )
    payment_term_days = models.PositiveIntegerField(
        default=30,
        verbose_name=_('付款期限天数'),
    )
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
        from .services.revenue_pricing_state import validate_instance
        validate_instance(self)
        if self.billing_cycle_mode not in ('calendar', 'anniversary'):
            raise ValidationError({'billing_cycle_mode': _('无效的周期模式。')})
        if self.rule_type != 'recurring' and self.billing_cycle_mode != 'calendar':
            raise ValidationError({'billing_cycle_mode': _('对日模式仅适用于周期性计费。')})
        if self.rule_type == 'recurring':
            if (
                not self.billing_cycle
                or not self.billing_direction
                or self.bill_generation_day is None
            ):
                raise ValidationError(_('周期性计费规则必须且只能填写计费周期、计费方向和账单生成日。'))
        elif self.rule_type in ('milestone', 'one_time'):
            if self.billing_cycle or self.billing_direction or self.bill_generation_day is not None:
                raise ValidationError(_('阶段性和一次性计费规则不使用周期设置。'))
            if not self.receivable_date and (not self.pk or (self.is_active and self.status == 'effective')):
                raise ValidationError({'receivable_date': _('请填写应收日期。')})

        if self.rule_type == 'recurring' and self.is_active and self.status == 'effective':
            other_rules = RevenueBillingRule.objects.filter(
                contract_line=self.contract_line,
                rule_type='recurring',
                is_active=True,
                status='effective',
            )
            if self.pk:
                other_rules = other_rules.exclude(pk=self.pk)

            s1 = self.valid_from or datetime.date.min
            e1 = self.valid_to or datetime.date.max
            for other in other_rules:
                s2 = other.valid_from or datetime.date.min
                e2 = other.valid_to or datetime.date.max
                if max(s1, s2) <= min(e1, e2):
                    raise ValidationError(_('同一合同项在重叠的有效期间内只能存在一条生效的周期性计费规则。'))

        if self.pk:
            has_active_billed = self.billing_segments.filter(receivable_line__status='active').exists()
            if has_active_billed:
                old = RevenueBillingRule.objects.filter(pk=self.pk).first()
                if old:
                    frozen_fields = [
                        'rule_type', 'billing_cycle', 'billing_cycle_mode',
                        'receivable_date', 'fixed_amount', 'milestone_percentage', 'amount_method',
                        'contract_line_id', 'contract_version_id',
                        'billing_direction', 'billing_month_offset',
                        'bill_generation_day', 'is_month_end', 'payment_term_days',
                    ]
                    if old.billing_cycle_mode == 'anniversary':
                        frozen_fields.append('valid_from')
                        if old.valid_from is None and old.contract_line_id != self.contract_line_id:
                            raise ValidationError(_('已出账对日规则的锚点合同项不可修改。'))
                    for field in frozen_fields:
                        if getattr(old, field) != getattr(self, field):
                            raise ValidationError(_(f'该规则已产生有效出账记录，关键计费字段 [{field}] 已冻结，不可修改。'))

    def __str__(self):
        label = f'{self.contract_line} {self.get_rule_type_display()}'
        if self.rule_type in ('milestone', 'one_time'):
            return f'{label} {self.receivable_date or "待补日期"}'
        return label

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
        return reverse('plugins:netbox_contract:revenuebillingsegment', args=[self.pk])





class RevenueReceivableBill(ContractBaseModel):
    bill_code = models.CharField(max_length=100, unique=True)
    customer = models.ForeignKey(RevenueCustomer, on_delete=models.PROTECT, related_name='receivable_bills')
    contract = models.ForeignKey(RevenueContract, on_delete=models.PROTECT, related_name='receivable_bills')
    project = models.ForeignKey(RevenueProject, on_delete=models.PROTECT, related_name='receivable_bills', blank=True, null=True)
    billing_period = models.CharField(max_length=50)
    receivable_date = models.DateField()
    due_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    sla_deduction = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, editable=False, verbose_name=_('SLA扣款'),
    )
    net_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    invoiced_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    receipted_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    confirm_status = models.CharField(max_length=50, choices=RevenueConfirmStatusChoices)
    invoice_status = models.CharField(max_length=50, choices=RevenueInvoiceStatusChoices)
    receipt_status = models.CharField(max_length=50, choices=RevenueReceiptStatusChoices)
    ageing_status = models.CharField(max_length=50, choices=RevenueAgeingStatusChoices)
    risk_status = models.CharField(max_length=50, choices=RevenueRiskStatusChoices)
    coordination_status = models.CharField(
        max_length=50,
        choices=RevenueCoordinationStatusChoices,
        default='pending',
        verbose_name=_('商务协同状态')
    )
    expected_pay_date = models.DateField(
        blank=True,
        null=True,
        verbose_name=_('预计回款日期')
    )
    coordination_notes = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name=_('协同沟通备注')
    )

    class Meta:
        ordering = ('-receivable_date',)
        constraints = [models.CheckConstraint(
            condition=models.Q(sla_deduction__gte=0, sla_deduction__lte=models.F('amount'))
            & models.Q(net_amount=models.F('amount') - models.F('sla_deduction')),
            name='revenue_bill_valid_sla_amounts',
        )]
        verbose_name = _('收入应收账单')
        verbose_name_plural = _('收入应收账单')

    def clean(self):
        super().clean()
        from .services.revenue_pricing_state import validate_instance
        validate_instance(self)
        if self.confirm_status == 'canceled' and self.pk:
            if RevenueInvoiceMapping.objects.filter(receivable_line__bill=self, status='active').exists():
                raise ValidationError(_('该账单存在有效的发票映射，无法作废。'))
            if RevenueReceiptAllocation.objects.filter(receivable_line__bill=self, status='active').exists():
                raise ValidationError(_('该账单存在有效的回款分配，无法作废。'))

    def save(self, *args, **kwargs):
        if self.confirm_status == 'canceled' and self.pk:
            with transaction.atomic():
                if self.contract_id:
                    RevenueContract.objects.select_for_update().get(pk=self.contract_id)
                locked_bill = RevenueReceivableBill.objects.select_for_update().get(pk=self.pk)
                locked_lines = list(RevenueReceivableLine.objects.select_for_update().filter(bill=locked_bill))
                line_ids = [l.pk for l in locked_lines]
                if RevenueInvoiceMapping.objects.filter(receivable_line_id__in=line_ids, status='active').exists():
                    raise ValidationError(_('该账单存在有效的发票映射，无法作废。'))
                if RevenueReceiptAllocation.objects.filter(receivable_line_id__in=line_ids, status='active').exists():
                    raise ValidationError(_('该账单存在有效的回款分配，无法作废。'))
                super().save(*args, **kwargs)
                RevenueReceivableLine.objects.filter(bill=self, status='active').update(status='canceled', generation_paused=True)
                return
        super().save(*args, **kwargs)
        if self.confirm_status == 'canceled':
            self.lines.filter(status='active').update(status='canceled')

    def __str__(self):
        return self.bill_code

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuereceivablebill', args=[self.pk])


class RevenueReceivableLine(ContractBaseModel):
    review_history = models.JSONField(default=list, editable=False)
    generation_paused = models.BooleanField(default=False, editable=False)
    bill = models.ForeignKey(RevenueReceivableBill, on_delete=models.CASCADE, related_name='lines', verbose_name=_('应收账单'))
    contract_line = models.ForeignKey(RevenueContractLine, on_delete=models.PROTECT, related_name='receivable_lines', verbose_name=_('合同项'))
    billing_rule = models.ForeignKey(RevenueBillingRule, on_delete=models.PROTECT, related_name='receivable_lines', verbose_name=_('计费规则'))
    status = models.CharField(
        max_length=50,
        choices=RevenueLineStatusActiveChoices,
        default='active',
        verbose_name=_('出账状态'),
    )
    canonical_period = models.CharField(max_length=50, blank=True, default='', verbose_name=_('服务账期'))
    start_date = models.DateField(verbose_name=_('计费开始日'))
    end_date = models.DateField(verbose_name=_('计费截止日'))
    receivable_date = models.DateField(verbose_name=_('应收日期'))
    due_date = models.DateField(verbose_name=_('到期日期'))
    amount = models.DecimalField(max_digits=14, decimal_places=2, verbose_name=_('原始金额/额度消耗'))
    sla_deduction = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)],
        verbose_name=_('SLA扣款'), help_text=_('填写非负扣款金额，应收净额自动计算。'),
    )
    net_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False, verbose_name=_('应收净额'))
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
            models.CheckConstraint(
                condition=models.Q(sla_deduction__gte=0, sla_deduction__lte=models.F('amount'))
                & models.Q(net_amount=models.F('amount') - models.F('sla_deduction')),
                name='revenue_line_valid_sla_amounts',
            ),
        ]
        verbose_name = _('收入应收明细')
        verbose_name_plural = _('收入应收明细')

    def clean(self):
        super().clean()
        from .services.revenue_pricing_state import validate_instance
        validate_instance(self)
        if self.receivable_date and self.due_date and self.due_date < self.receivable_date:
            raise ValidationError(_('应收明细到期日不能早于应收形成日。'))
        if self.net_amount != self.amount - self.sla_deduction:
            raise ValidationError(_('应收明细净额必须等于原始金额减SLA扣款。'))
        if self.billing_rule_id and self.contract_line_id:
            if self.billing_rule.contract_line_id != self.contract_line_id:
                raise ValidationError(_('应收明细的计费规则必须属于所选合同项。'))

    def __str__(self):
        return f'{self.bill.bill_code} {self.start_date} - {self.end_date}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuereceivableline', args=[self.pk])

class RevenueSettlementOperation(models.Model):
    """Durable replay protection for a contract settlement form submission."""

    id = models.BigAutoField(primary_key=True)
    key = models.CharField(max_length=64, unique=True)
    contract = models.ForeignKey(RevenueContract, on_delete=models.CASCADE, related_name='+')
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()


class RevenueInvoice(ContractBaseModel):
    invoice_code = models.CharField(max_length=100, unique=True)
    customer = models.ForeignKey(RevenueCustomer, on_delete=models.PROTECT, related_name='revenue_invoices')
    invoice_type = models.CharField(max_length=50, choices=(('paper', _('纸质票据')), ('electronic', _('电子票据')), ('other', _('其他'))))
    invoice_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    source_system = models.CharField(max_length=50, choices=RevenueSourceSystemChoices)
    external_id = models.CharField(max_length=100, blank=True)
    sync_status = models.CharField(max_length=50, choices=RevenueSyncStatusChoices, default='pending')
    sync_log = models.TextField(blank=True)

    class Meta:
        ordering = ('-invoice_date',)
        verbose_name = _('收入发票')
        verbose_name_plural = _('收入发票')

    @property
    def total_line_amount(self):
        return self.lines.aggregate(total=models.Sum('amount'))['total'] or Decimal('0')

    def clean(self):
        super().clean()
        if self.pk and self.total_line_amount != self.amount:
            raise ValidationError(_('收入发票金额必须等于发票明细金额合计。'))

    def __str__(self):
        return self.invoice_code

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenueinvoice', args=[self.pk])


class RevenueInvoiceLine(ContractBaseModel):
    invoice = models.ForeignKey(RevenueInvoice, on_delete=models.CASCADE, related_name='lines')
    line_no = models.PositiveIntegerField()
    external_line_id = models.CharField(max_length=100, blank=True)
    item_name = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        ordering = ('invoice', 'line_no')
        constraints = [models.UniqueConstraint(fields=['invoice', 'line_no'], name='unique_revenue_invoice_line_no')]
        verbose_name = _('收入发票明细')
        verbose_name_plural = _('收入发票明细')

    def __str__(self):
        return f'{self.invoice.invoice_code} #{self.line_no}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenueinvoiceline', args=[self.pk])


class RevenueInvoiceMapping(ContractBaseModel):
    receivable_line = models.ForeignKey(RevenueReceivableLine, on_delete=models.PROTECT, related_name='invoice_mappings')
    invoice_line = models.ForeignKey(RevenueInvoiceLine, on_delete=models.PROTECT, related_name='receivable_mappings')
    mapped_amount = models.DecimalField(max_digits=14, decimal_places=2)
    status = models.CharField(max_length=50, choices=RevenueMappingStatusChoices, default='active')
    operator = models.CharField(max_length=100)
    approval_batch_no = models.CharField(max_length=100)

    class Meta:
        ordering = ('receivable_line', 'invoice_line')
        constraints = [
            models.UniqueConstraint(
                fields=['receivable_line', 'invoice_line'],
                condition=models.Q(status='active'),
                name='unique_active_revenue_invoice_mapping',
            )
        ]
        verbose_name = _('收入发票映射')
        verbose_name_plural = _('收入发票映射')

    def _active_total_for(self, field_name):
        value = getattr(self, field_name)
        queryset = RevenueInvoiceMapping.objects.filter(status='active', **{field_name: value})
        if self.pk:
            queryset = queryset.exclude(pk=self.pk)
        return queryset.aggregate(total=models.Sum('mapped_amount'))['total'] or Decimal('0')

    def clean(self):
        super().clean()
        if self.status != 'active':
            return
        if self.receivable_line.status != 'active' or self.receivable_line.bill.confirm_status != 'confirmed':
            raise ValidationError(_('只能对有效且所属账单已确认的应收明细创建发票映射。'))
        if self._active_total_for('receivable_line') + self.mapped_amount > self.receivable_line.net_amount:
            raise ValidationError(_('映射金额超过应收明细净额。'))
        if self._active_total_for('invoice_line') + self.mapped_amount > self.invoice_line.amount:
            raise ValidationError(_('映射金额超过发票明细金额。'))

    def save(self, *args, **kwargs):
        with transaction.atomic():
            # Serialize shared invoice capacity across contracts and entry points.
            old = type(self).objects.filter(pk=self.pk).first() if self.pk else None
            target_ids = {self.receivable_line_id}
            source_ids = {self.invoice_line_id}
            if old:
                target_ids.add(old.receivable_line_id)
                source_ids.add(old.invoice_line_id)
            contract_ids = RevenueReceivableLine.objects.filter(pk__in=target_ids).values_list('bill__contract_id', flat=True)
            list(RevenueContract.objects.select_for_update().filter(pk__in=contract_ids).order_by('pk'))
            invoice_ids = RevenueInvoiceLine.objects.filter(pk__in=source_ids).values_list('invoice_id', flat=True)
            list(RevenueInvoice.objects.select_for_update().filter(pk__in=invoice_ids).order_by('pk'))
            list(RevenueInvoiceLine.objects.select_for_update().filter(pk__in=source_ids).order_by('pk'))
            bill_ids = RevenueReceivableLine.objects.filter(pk__in=target_ids).values_list('bill_id', flat=True)
            list(RevenueReceivableBill.objects.select_for_update().filter(pk__in=bill_ids).order_by('pk'))
            if self.status == 'active' and self.receivable_line_id:
                line = RevenueReceivableLine.objects.select_for_update().select_related('bill').get(pk=self.receivable_line_id)
                self.receivable_line = line
                self.clean()
                if line.status != 'active' or line.bill.confirm_status != 'confirmed':
                    raise ValidationError(_('只能对有效且所属账单已确认的应收明细创建发票映射。'))
            super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.receivable_line} -> {self.invoice_line}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenueinvoicemapping', args=[self.pk])


class RevenueReceipt(ContractBaseModel):
    customer = models.ForeignKey(RevenueCustomer, on_delete=models.PROTECT, related_name='receipts')
    receipt_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    allocated_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    unallocated_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    bank_flow_no = models.CharField(max_length=100, unique=True)
    payer_name = models.CharField(max_length=200)
    status = models.CharField(max_length=50, choices=RevenueReceiptMatchStatusChoices, default='unmatched')
    source_system = models.CharField(max_length=50, choices=RevenueSourceSystemChoices)
    external_id = models.CharField(max_length=100, blank=True)
    sync_status = models.CharField(max_length=50, choices=RevenueSyncStatusChoices, default='pending')
    sync_log = models.TextField(blank=True)

    class Meta:
        ordering = ('-receipt_date',)
        constraints = [models.CheckConstraint(condition=models.Q(unallocated_amount__gte=0), name='revenue_receipt_unallocated_nonnegative')]
        verbose_name = _('收入回款')
        verbose_name_plural = _('收入回款')

    def update_totals(self):
        allocated_total = self.allocations.filter(status='active').aggregate(
            total=models.Sum('allocated_amount')
        )['total'] or Decimal('0')
        self.allocated_total = allocated_total
        self.unallocated_amount = self.amount - allocated_total
        if allocated_total == 0:
            self.status = 'unmatched'
        elif allocated_total < self.amount:
            self.status = 'partially_allocated'
        else:
            self.status = 'fully_allocated'
        self.save(update_fields=['allocated_total', 'unallocated_amount', 'status'])

    def __str__(self):
        return self.bank_flow_no

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuereceipt', args=[self.pk])


class RevenueReceiptAllocation(ContractBaseModel):
    receipt = models.ForeignKey(RevenueReceipt, on_delete=models.PROTECT, related_name='allocations')
    receivable_line = models.ForeignKey(RevenueReceivableLine, on_delete=models.PROTECT, related_name='receipt_allocations')
    invoice_mapping = models.ForeignKey(RevenueInvoiceMapping, on_delete=models.PROTECT, related_name='receipt_allocations', blank=True, null=True)
    allocated_amount = models.DecimalField(max_digits=14, decimal_places=2)
    allocation_type = models.CharField(max_length=50, choices=RevenueReceiptAllocationTypeChoices)
    status = models.CharField(max_length=50, choices=RevenueActiveStatusChoices, default='active')
    operator = models.CharField(max_length=100)
    approval_batch_no = models.CharField(max_length=100)

    class Meta:
        ordering = ('receipt',)
        verbose_name = _('收入回款分配')
        verbose_name_plural = _('收入回款分配')

    def _active_total(self, **filters):
        queryset = RevenueReceiptAllocation.objects.filter(status='active', **filters)
        if self.pk:
            queryset = queryset.exclude(pk=self.pk)
        return queryset.aggregate(total=models.Sum('allocated_amount'))['total'] or Decimal('0')

    def _active_total_for_invoice_mapping(self):
        if not self.invoice_mapping:
            return Decimal('0')
        return self._active_total(invoice_mapping=self.invoice_mapping)

    def _active_total_for_receivable_line(self):
        if not self.receivable_line_id:
            return Decimal('0')
        return self._active_total(receivable_line=self.receivable_line)

    def _active_total_for_receipt(self):
        if not self.receipt_id:
            return Decimal('0')
        return self._active_total(receipt=self.receipt)

    def clean(self):
        super().clean()
        if self.allocated_amount is not None and self.allocated_amount <= 0:
            raise ValidationError(_('\u56de\u6b3e\u5206\u914d\u91d1\u989d\u5fc5\u987b\u5927\u4e8e0\u3002'))
        if self.receivable_line_id is None:
            raise ValidationError(_('\u56de\u6b3e\u5206\u914d\u5fc5\u987b\u5173\u8054\u5e94\u6536\u660e\u7ec6\u3002'))
        if self.invoice_mapping and self.invoice_mapping.receivable_line_id != self.receivable_line_id:
            raise ValidationError(_('\u53d1\u7968\u6620\u5c04\u5173\u8054\u7684\u5e94\u6536\u660e\u7ec6\u5fc5\u987b\u4e0e\u5206\u914d\u8bb0\u5f55\u7684\u5e94\u6536\u660e\u7ec6\u4e00\u81f4\u3002'))
        if self.status == 'active':
            if self.receivable_line.status != 'active' or self.receivable_line.bill.confirm_status != 'confirmed':
                raise ValidationError(_('只能对有效且所属账单已确认的应收明细进行回款分配。'))
            if self._active_total_for_receipt() + self.allocated_amount > self.receipt.amount:
                raise ValidationError(_('\u56de\u6b3e\u5206\u914d\u91d1\u989d\u8d85\u8fc7\u56de\u6b3e\u5230\u8d26\u91d1\u989d\u3002'))
            if self._active_total_for_receivable_line() + self.allocated_amount > self.receivable_line.net_amount:
                raise ValidationError(_('\u56de\u6b3e\u5206\u914d\u91d1\u989d\u8d85\u8fc7\u5e94\u6536\u660e\u7ec6\u51c0\u989d\u3002'))
            if self.invoice_mapping:
                if self._active_total_for_invoice_mapping() + self.allocated_amount > self.invoice_mapping.mapped_amount:
                    raise ValidationError(_('\u56de\u6b3e\u5206\u914d\u91d1\u989d\u8d85\u8fc7\u53d1\u7968\u6620\u5c04\u91d1\u989d\u3002'))

    def save(self, *args, **kwargs):
        self.full_clean()
        previous = None
        if self.pk:
            previous = RevenueReceiptAllocation.objects.filter(pk=self.pk).first()
        with transaction.atomic():
            target_ids = {self.receivable_line_id}
            receipt_ids = {self.receipt_id}
            if previous:
                target_ids.add(previous.receivable_line_id)
                receipt_ids.add(previous.receipt_id)
            contract_ids = RevenueReceivableLine.objects.filter(pk__in=target_ids).values_list('bill__contract_id', flat=True)
            list(RevenueContract.objects.select_for_update().filter(pk__in=contract_ids).order_by('pk'))
            list(RevenueReceipt.objects.select_for_update().filter(pk__in=receipt_ids).order_by('pk'))
            bill_ids = RevenueReceivableLine.objects.filter(pk__in=target_ids).values_list('bill_id', flat=True)
            list(RevenueReceivableBill.objects.select_for_update().filter(pk__in=bill_ids).order_by('pk'))
            if self.status == 'active' and self.receivable_line_id:
                line = RevenueReceivableLine.objects.select_for_update().select_related('bill').get(pk=self.receivable_line_id)
                self.receivable_line = line
                self.clean()
                if line.status != 'active' or line.bill.confirm_status != 'confirmed':
                    raise ValidationError(_('只能对有效且所属账单已确认的应收明细进行回款分配。'))
            super().save(*args, **kwargs)
            self.receipt.update_totals()
            if previous and previous.receipt_id != self.receipt_id:
                previous.receipt.update_totals()

    def delete(self, *args, **kwargs):
        receipt = self.receipt
        with transaction.atomic():
            result = super().delete(*args, **kwargs)
            receipt.update_totals()
            return result

    def __str__(self):
        return f'{self.receipt} {self.allocated_amount}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuereceiptallocation', args=[self.pk])

class RevenueSyncLog(ContractBaseModel):
    source_system = models.CharField(max_length=50, choices=RevenueSourceSystemChoices)
    entity_type = models.CharField(max_length=50, choices=RevenueSyncEntityTypeChoices)
    entity_id = models.CharField(max_length=100)
    external_id = models.CharField(max_length=100)
    sync_direction = models.CharField(max_length=20, choices=(('INBOUND', _('入站')), ('OUTBOUND', _('出站'))))
    sync_status = models.CharField(max_length=50, choices=RevenueSyncStatusChoices)
    request_payload = models.JSONField(blank=True, null=True)
    response_payload = models.JSONField(blank=True, null=True)
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ('-created',)
        verbose_name = _('收入同步日志')
        verbose_name_plural = _('收入同步日志')

    def __str__(self):
        return f'{self.source_system} {self.entity_type} {self.sync_status}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_contract:revenuesynclog', args=[self.pk])


def _apply_revenue_verbose_names():
    verbose_names = {
        RevenueCustomer: {
            'name': '名称', 'short_name': '简称', 'usci': '统一社会信用代码', 'finance_code': '财务系统编码',
            'eip_code': 'EIP系统编码', 'customer_type': '客户类型', 'sales_owner': '销售负责人',
            'business_owner': '商务负责人', 'is_risk': '风险客户', 'address_phone': '地址与电话',
            'bank_account': '开户行及账号',
        },
        RevenueProject: {
            'name': '名称', 'customer': '客户', 'project_manager': '项目经理', 'sales_owner': '销售负责人',
            'business_owner': '商务负责人', 'project_type': '项目类型', 'status': '状态',
        },
        RevenueContract: {
            'contract_code': '合同编号', 'name': '合同名称', 'customer': '客户', 'contract_type': '合同计费类型',
            'projects': '项目', 'our_party': '我方签约主体', 'customer_party': '对方签约主体',
            'sign_date': '签约日期', 'start_date': '开始日期', 'end_date': '结束日期',
            'total_amount': '合同总金额', 'is_framework': '是否框架合同', 'status': '状态',
            'sales_owner': '销售负责人', 'business_owner': '商务负责人', 'source_system': '来源系统',
            'external_id': '外部系统ID', 'sync_status': '同步状态', 'sync_log': '同步日志',
        },
        RevenueContractProject: {'contract': '合同', 'project': '项目'},
        RevenueOrder: {
            'order_code': '订单/开工单编号', 'contract': '合同', 'project': '项目', 'name': '订单名称',
            'amount': '订单金额', 'start_date': '业务开始日期', 'end_date': '业务结束日期',
            'status': '状态', 'source_system': '来源系统', 'external_id': '外部系统ID',
        },
        RevenueContractVersion: {
            'contract': '合同', 'version_code': '版本号', 'change_type': '变更类型',
            'start_date': '生效日期', 'end_date': '失效日期', 'status': '状态',
        },
        RevenueContractLine: {
            'contract': '合同', 'contract_version': '合同版本', 'project': '项目', 'revenue_order': '订单/开工单',
            'product_category': '产品类别', 'charge_item': '合同项名称', 'unit_price': '单价',
            'quantity': '数量', 'unit': '单位', 'valid_from': '生效日期', 'valid_to': '失效日期',
            'status': '状态',
        },
        RevenueBillingRule: {
            'contract_line': '合同项', 'contract_version': '合同版本', 'rule_type': '计费方式',
            'receivable_date': '应收日期',
            'billing_cycle': '计费周期', 'billing_cycle_mode': '周期模式', 'billing_direction': '计费方向',
            'bill_generation_day': '账单生成日', 'proration_rule': '折算规则',
            'rounding_precision': '舍入精度', 'is_active': '是否启用', 'status': '状态',
        },
        RevenueBillingSegment: {
            'contract_line': '合同项', 'billing_rule': '计费规则', 'segment_start': '分段开始',
            'segment_end': '分段结束', 'unit_price': '单价', 'quantity': '数量', 'amount': '金额',
            'change_trigger': '触发原因', 'billing_rule_snapshot': '计费规则快照',
        },
        RevenueReceivableBill: {
            'bill_code': '应收账单编号', 'customer': '客户', 'contract': '合同', 'project': '项目',
            'billing_period': '账期', 'receivable_date': '应收日期', 'due_date': '到期日期',
            'amount': '原始金额', 'sla_deduction': 'SLA扣款', 'net_amount': '应收净额',
            'invoiced_amount': '已开票金额', 'receipted_amount': '已回款金额',
            'confirm_status': '确认状态', 'invoice_status': '开票状态', 'receipt_status': '回款状态',
            'ageing_status': '账龄状态', 'risk_status': '风险状态',
        },
        RevenueReceivableLine: {
            'bill': '应收账单', 'contract_line': '合同项', 'billing_rule': '计费规则',
            'start_date': '计费开始', 'end_date': '计费结束',
            'receivable_date': '应收日期', 'due_date': '到期日期', 'amount': '原始金额',
            'sla_deduction': 'SLA扣款', 'net_amount': '应收净额', 'risk_status': '风险状态',
            'idempotent_key': '幂等键',
        },
        RevenueInvoice: {
            'invoice_code': '发票号码', 'customer': '客户', 'invoice_type': '票据形式',
            'invoice_date': '开票日期', 'amount': '发票金额', 'source_system': '来源系统',
            'external_id': '外部系统ID', 'sync_status': '同步状态', 'sync_log': '同步日志',
        },
        RevenueInvoiceLine: {
            'invoice': '发票', 'line_no': '明细行号', 'external_line_id': '外部明细ID',
            'item_name': '项目名称', 'amount': '金额',
        },
        RevenueInvoiceMapping: {
            'receivable_line': '应收明细', 'invoice_line': '发票明细', 'mapped_amount': '映射金额',
            'status': '状态', 'operator': '经办人', 'approval_batch_no': '审批批次号',
        },
        RevenueReceipt: {
            'customer': '客户', 'receipt_date': '到账日期', 'amount': '到账金额',
            'allocated_total': '已分配金额', 'unallocated_amount': '待分配余额',
            'bank_flow_no': '银行流水号', 'payer_name': '付款方名称', 'status': '匹配状态',
            'source_system': '来源系统', 'external_id': '外部系统ID', 'sync_status': '同步状态',
            'sync_log': '同步日志',
        },
        RevenueReceiptAllocation: {
            'receipt': '回款', 'receivable_line': '应收明细', 'invoice_mapping': '发票映射',
            'allocated_amount': '分配金额', 'allocation_type': '分配类型',
            'status': '状态', 'operator': '经办人', 'approval_batch_no': '审批批次号',
        },
        RevenueSyncLog: {
            'source_system': '来源系统', 'entity_type': '实体类型', 'entity_id': '本地实体ID',
            'external_id': '外部系统ID', 'sync_direction': '同步方向', 'sync_status': '同步状态',
            'request_payload': '请求报文', 'response_payload': '响应报文', 'error_message': '错误信息',
        },
    }
    for model, names in verbose_names.items():
        for field_name, label in names.items():
            try:
                model._meta.get_field(field_name).verbose_name = _(label)
            except Exception:
                pass


_apply_revenue_verbose_names()
