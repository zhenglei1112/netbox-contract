import logging

from django.utils import timezone
from netbox.jobs import JobRunner, system_job

from .models import RevenueContract
from .services.revenue_review import generate_due


@system_job(interval=60)
class RevenueBillingJob(JobRunner):
    class Meta:
        name = '收入合同自动出账'

    def run(self, *args, **kwargs):
        today = timezone.localdate()
        result = {'created_bills': 0, 'created_lines': 0, 'failed_contracts': []}
        contracts = RevenueContract.objects.filter(status='effective').values_list('pk', 'contract_code')
        for pk, code in contracts.order_by('pk').iterator():
            try:
                bills, lines = generate_due(pk, today)
            except Exception as exc:
                logging.getLogger(__name__).exception('收入合同 %s 自动出账失败', code)
                result['failed_contracts'].append({'contract': code, 'error': str(exc)})
            else:
                result['created_bills'] += bills
                result['created_lines'] += lines
        self.job.data = result
        self.job.save(update_fields=['data'])
        if result['failed_contracts']:
            raise RuntimeError(f"有 {len(result['failed_contracts'])} 份合同出账失败，详见任务结果。")
