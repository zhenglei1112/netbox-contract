"""Read-only audit. Never repairs or recalculates persisted financial facts."""

import json

from django.core.management.base import BaseCommand
from django.db.models import Sum

from netbox_contract.models import RevenueContractLine, RevenueReceivableBill
from netbox_contract.services.revenue_pricing import ZERO, line_amount, validate_pricing, validate_rule
from netbox_contract.services.revenue_pricing_state import _active_lines, stage_batches


class Command(BaseCommand):
    help = '只读巡检计价、阶段金额、超额、顺序和账单汇总。'

    def handle(self, *args, **options):
        findings = []
        for line in RevenueContractLine.objects.all().iterator():
            errors = validate_pricing(line)
            for rule in line.billing_rules.all():
                errors.update({f'rule-{rule.pk}-{k}': v for k, v in validate_rule(rule, line).items()})
            rows = list(_active_lines(line))
            if line.billing_rules.exclude(rule_type='recurring').exists():
                if sum((r.net_amount for r in rows), ZERO) > line_amount(line):
                    errors['cap'] = '有效应收超过合同项金额'
                for batch in stage_batches(line):
                    if batch.skip_reason_code in (
                        'stage_cap_exceeded',
                        'invalid_stage_fields',
                        'duplicate_stage_order',
                        'duplicate_single_stage',
                        'negative_stage_delta',
                        'invalid_stage_batch',
                    ):
                        errors[f'rule-{batch.billing_rule_ids[0]}'] = batch.skip_reason
            if errors:
                findings.append({'contract_line': line.pk, 'errors': errors})
        for bill in RevenueReceivableBill.objects.exclude(confirm_status='canceled').iterator():
            sums = bill.lines.filter(status='active').aggregate(
                amount=Sum('amount'), sla_deduction=Sum('sla_deduction'), net_amount=Sum('net_amount')
            )
            if any(getattr(bill, k) != (v or ZERO) for k, v in sums.items()):
                findings.append({'bill': bill.pk, 'errors': {'totals': '账单缓存与有效明细汇总不一致'}})
        self.stdout.write(json.dumps({'count': len(findings), 'findings': findings}, ensure_ascii=False, indent=2))
