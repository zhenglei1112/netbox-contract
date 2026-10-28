"""Project totals derived from confirmed receivable facts, without stored caches."""

from decimal import Decimal

from django.db.models import DecimalField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce


PROJECT_TOTAL_LABELS = {
    'accumulated_receivable': '累计应收金额',
    'accumulated_invoice': '累计开票金额',
    'accumulated_receipt': '累计回款金额',
}


def annotate_project_totals(queryset):
    from ..models import RevenueInvoiceMapping, RevenueReceiptAllocation, RevenueReceivableLine

    lines = RevenueReceivableLine.objects.filter(
        status='active', bill__confirm_status='confirmed',
    )
    mappings = RevenueInvoiceMapping.objects.filter(
        status='active', receivable_line__status='active',
        receivable_line__bill__confirm_status='confirmed',
    )
    allocations = RevenueReceiptAllocation.objects.filter(
        status='active', receivable_line__status='active',
        receivable_line__bill__confirm_status='confirmed',
    )
    sources = {
        'accumulated_receivable': (lines, 'contract_line__project_id', 'net_amount'),
        'accumulated_invoice': (mappings, 'receivable_line__contract_line__project_id', 'mapped_amount'),
        'accumulated_receipt': (allocations, 'receivable_line__contract_line__project_id', 'allocated_amount'),
    }
    annotations = {}
    for name, (source, project_path, amount) in sources.items():
        totals = (
            source.filter(**{project_path: OuterRef('pk')}).order_by()
            .values(project_path).annotate(total=Sum(amount)).values('total')
        )
        annotations[f'_{name}'] = Coalesce(
            Subquery(totals), Value(Decimal('0')),
            output_field=DecimalField(max_digits=14, decimal_places=2),
        )
    return queryset.annotate(**annotations)


def project_total(project, name):
    if project.pk is None:
        return Decimal('0')
    annotation = f'_{name}'
    if annotation in project.__dict__:
        return project.__dict__[annotation]
    return annotate_project_totals(type(project).objects.filter(pk=project.pk)).values_list(
        annotation, flat=True,
    ).get()
