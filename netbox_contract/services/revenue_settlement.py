"""Atomic contract-scoped invoice mapping and receipt allocation."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum


ZERO = Decimal('0')


def total(queryset, field):
    return queryset.filter(status='active').aggregate(value=Sum(field))['value'] or ZERO


def remaining(line, kind):
    if kind == 'invoice':
        return line.net_amount - total(line.invoice_mappings, 'mapped_amount')
    return line.net_amount - total(line.receipt_allocations, 'allocated_amount')


def settle(*, contract, kind, mode, document, invoice_lines, rows, operator, batch, token):
    """Caller supplies permission-checked objects; recheck facts under shared locks.

    Lock order: contract, source document, source invoice lines, target bills,
    target receivables. The operation record makes even register-only replays safe.
    """
    from .. import models as m

    if kind not in ('invoice', 'receipt') or mode not in ('existing', 'new'):
        raise ValidationError('无效的关联操作。')
    with transaction.atomic():
        contract = m.RevenueContract.objects.select_for_update().get(pk=contract.pk)
        previous = m.RevenueSettlementOperation.objects.filter(key=token, contract=contract).first()
        if previous:
            return previous.result
        model = m.RevenueInvoice if kind == 'invoice' else m.RevenueReceipt
        if mode == 'existing':
            document = model.objects.select_for_update().get(pk=document.pk)
        elif document.pk:
            raise ValidationError('新建记录不能指定已有记录。')
        if document.customer_id != contract.customer_id:
            raise ValidationError('发票或回款客户必须与合同客户一致。')
        if document.amount <= ZERO:
            raise ValidationError('发票或回款总额必须大于零。')

        if mode == 'new':
            # Invoice.clean() checks the detail total only after the header exists.
            document.full_clean()
            document.save()
            if kind == 'invoice':
                if not invoice_lines or sum((r['amount'] for r in invoice_lines), ZERO) != document.amount:
                    raise ValidationError('发票明细金额合计必须等于发票总额。')
                created = {}
                for index, data in enumerate(invoice_lines, 1):
                    detail = m.RevenueInvoiceLine(invoice=document, line_no=index, **data)
                    detail.full_clean()
                    detail.save()
                    created[index] = detail
            else:
                document.update_totals()
        else:
            document.full_clean()

        if kind == 'invoice':
            sources = {r.pk: r for r in m.RevenueInvoiceLine.objects.select_for_update()
                       .filter(invoice=document).order_by('pk')}
        else:
            sources = {}
        target_ids = {r['receivable_line'].pk for r in rows}
        bill_ids = m.RevenueReceivableLine.objects.filter(pk__in=target_ids).values_list('bill_id', flat=True)
        bills = list(m.RevenueReceivableBill.objects.select_for_update().filter(pk__in=bill_ids).order_by('pk'))
        targets = {r.pk: r for r in m.RevenueReceivableLine.objects.select_for_update()
                   .filter(pk__in=target_ids).select_related('bill', 'contract_line').order_by('pk')}
        amount = ZERO
        seen = set()
        for row in rows:
            target = targets.get(row['receivable_line'].pk)
            if (not target or target.bill.contract_id != contract.pk
                    or target.contract_line.contract_id != contract.pk
                    or target.bill.customer_id != contract.customer_id
                    or target.status != 'active' or target.bill.confirm_status != 'confirmed'):
                raise ValidationError('只能关联本合同已确认账单中的有效应收明细。')
            value = row['amount']
            if value <= ZERO or value > remaining(target, kind):
                raise ValidationError('本次金额必须大于零，且不能超过应收剩余金额。')
            common = dict(receivable_line=target, operator=operator, approval_batch_no=batch, status='active')
            if kind == 'invoice':
                if mode == 'new' and row['new_line_no'] not in created:
                    raise ValidationError('分配行引用了不存在的发票明细序号。')
                detail_id = created[row['new_line_no']].pk if mode == 'new' else row['invoice_line'].pk
                detail = sources.get(detail_id)
                if not detail or detail.amount - total(detail.receivable_mappings, 'mapped_amount') < value:
                    raise ValidationError('所选发票明细不属于当前发票或可用余额不足。')
                key = (target.pk, detail.pk)
                if key in seen or m.RevenueInvoiceMapping.objects.filter(
                        receivable_line=target, invoice_line=detail, status='active').exists():
                    raise ValidationError('该发票明细已关联此应收，请选择其他明细或调整已有映射。')
                entry = m.RevenueInvoiceMapping(invoice_line=detail, mapped_amount=value, **common)
            else:
                if document.amount - total(document.allocations, 'allocated_amount') < value:
                    raise ValidationError('回款可用余额不足。')
                mapping = row.get('invoice_mapping')
                if mapping:
                    mapping = m.RevenueInvoiceMapping.objects.select_for_update().get(pk=mapping.pk)
                    if (mapping.status != 'active' or mapping.receivable_line_id != target.pk
                            or mapping.invoice_line.invoice.customer_id != contract.customer_id
                            or mapping.mapped_amount - total(mapping.receipt_allocations, 'allocated_amount') < value):
                        raise ValidationError('对应发票必须是该应收的有效映射，且剩余可核销金额足够。')
                key = (target.pk, mapping.pk if mapping else None)
                if key in seen:
                    raise ValidationError('本次分配包含重复的应收与发票组合，请合并金额。')
                entry = m.RevenueReceiptAllocation(
                    receipt=document, invoice_mapping=mapping, allocated_amount=value,
                    allocation_type='direct_receipt', **common,
                )
            seen.add(key)
            entry.full_clean()
            entry.save()
            amount += value

        # Keep cached bill totals consistent with the facts shown on the detail page.
        for bill in bills:
            mappings = m.RevenueInvoiceMapping.objects.filter(
                receivable_line__bill=bill, receivable_line__status='active')
            allocations = m.RevenueReceiptAllocation.objects.filter(
                receivable_line__bill=bill, receivable_line__status='active')
            bill.invoiced_amount = total(mappings, 'mapped_amount')
            bill.receipted_amount = total(allocations, 'allocated_amount')
            bill.invoice_status = 'uninvoiced' if not bill.invoiced_amount else (
                'fully_invoiced' if bill.invoiced_amount >= bill.net_amount else 'partially_invoiced')
            bill.receipt_status = 'unpaid' if not bill.receipted_amount else (
                'fully_paid' if bill.receipted_amount >= bill.net_amount else 'partially_paid')
            bill.save(update_fields=['invoiced_amount', 'receipted_amount', 'invoice_status', 'receipt_status'])
        result = dict(document_id=document.pk, label=str(document), amount=f'{amount:.2f}', count=len(rows),
                      target_ids=sorted(target_ids))
        if kind == 'invoice':
            used = total(m.RevenueInvoiceMapping.objects.filter(invoice_line__invoice=document), 'mapped_amount')
        else:
            used = total(document.allocations, 'allocated_amount')
        result['remaining'] = f'{document.amount - used:.2f}'
        m.RevenueSettlementOperation.objects.create(key=token, contract=contract, result=result)
        return result
