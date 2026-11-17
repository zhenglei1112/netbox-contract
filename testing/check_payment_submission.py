"""Exercise submission validation with real SQLite queries and ModelForm saves."""
import ast
import importlib.util
from datetime import datetime, timezone as datetime_timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import check_payment_orders  # Configure the standalone Django test environment.
from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, models, transaction
from django.test import override_settings

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('payment_orders_service', ROOT / 'netbox_contract/services/payment_orders.py')
service = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service)


class Contract(models.Model):
    class Meta:
        app_label = 'auth'


class Payment(models.Model):
    number = models.CharField(max_length=100)
    status = models.CharField(max_length=50, default='计划')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    template = models.BooleanField(default=False)
    contracts = models.ManyToManyField(Contract)

    class Meta:
        app_label = 'auth'

    def clean(self):
        super().clean()
        service.validate_payment_submission(self)


class Order(models.Model):
    number = models.CharField(max_length=100)
    contract_id = models.IntegerField()
    stage = models.CharField(max_length=20, default='payment')
    status = models.CharField(max_length=20, default='active')
    current_position = models.IntegerField(default=0)
    steps_snapshot = models.JSONField(default=list)

    class Meta:
        app_label = 'auth'


class Task(models.Model):
    order_id = models.IntegerField()
    position = models.IntegerField(default=0)
    status = models.CharField(max_length=20, default='pending')
    comment = models.TextField(blank=True)
    external_reference = models.CharField(max_length=200, blank=True)

    class Meta:
        app_label = 'auth'


class Document(models.Model):
    order_id = models.IntegerField()
    material = models.CharField(max_length=20, default='acceptance')
    kind = models.CharField(max_length=20, default='form')
    version = models.IntegerField(default=1)
    form_data = models.JSONField(default=dict)
    removed_at = models.DateTimeField(null=True)

    class Meta:
        app_label = 'auth'


class PaymentForm(forms.ModelForm):
    class Meta:
        model = Payment
        fields = ('number', 'status', 'amount', 'template', 'contracts')

    def _post_clean(self):
        # NetBoxModelForm passes pending M2M selections to model validation.
        self.instance._m2m_values = {'contracts': list(self.cleaned_data.get('contracts', []))}
        super()._post_clean()


class PaymentSubmissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with connection.schema_editor() as editor:
            for model in (Contract, Payment, Order, Document, Task):
                editor.create_model(model)

    @classmethod
    def tearDownClass(cls):
        with connection.schema_editor() as editor:
            for model in (Task, Document, Order, Payment, Contract):
                editor.delete_model(model)

    def setUp(self):
        self.actor = SimpleNamespace(get_full_name=lambda: '张三', get_username=lambda: 'zhangsan')
        Payment.contracts.through.objects.all().delete()
        for model in (Task, Payment, Document, Order, Contract):
            model.objects.all().delete()
        self.contract = Contract.objects.create()
        self.payment = Payment.objects.create(number='付款 OA-001、OA-002', amount=Decimal('100'))
        self.payment.contracts.add(self.contract)
        self.order('OA-001', '40')
        self.order('OA-002', '60')
        self.patches = [patch.object(service.apps, 'is_installed', return_value=True),
                        patch.object(service.apps, 'get_model', side_effect=lambda app, name: {
                            'MaintenanceOrder': Order, 'MaintenanceDocument': Document, 'MaintenanceTask': Task,
                        }[name])]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def order(self, number, amount, contract=None, stage='payment'):
        order = Order.objects.create(number=number, contract_id=(contract or self.contract).pk, stage=stage)
        order.steps_snapshot = [{'key': 'payment_plan', 'stage': 'payment', 'name': '生成付款'},
                                {'key': 'payment_review', 'stage': 'payment', 'name': '付款部门审核'}]
        order.save()
        Task.objects.create(order_id=order.pk)
        Document.objects.create(order_id=order.pk, form_data={'settlement_amount': amount})
        return order

    def workflow(self, fail_number=None, permission=False):
        def complete(*, pk, actor, comment, external_reference=''):
            task = Task.objects.get(pk=pk)
            order = Order.objects.get(pk=task.order_id)
            if order.number == fail_number:
                if permission:
                    raise PermissionDenied('任务已分配给其他人员')
                raise ValidationError('缺少用印扫描件')
            task.status = 'completed'
            task.comment = comment
            task.external_reference = external_reference
            task.save()
            if order.current_position + 1 == len(order.steps_snapshot):
                if not external_reference:
                    raise ValidationError('缺少财务业务单号')
                order.status = 'completed'
            else:
                order.current_position += 1
                Task.objects.create(order_id=order.pk, position=order.current_position)
            order.save()
        return SimpleNamespace(complete_task=Mock(side_effect=complete))

    def advance(self, form, workflow):
        self.assertTrue(form.is_valid(), form.errors)
        with patch.object(service, 'import_module', return_value=workflow), patch.object(
            service.apps, 'get_app_config', return_value=SimpleNamespace(name='netbox_oa'),
        ):
            return service.save_payment_and_advance(form.instance, form.save, self.actor)

    def test_submit_advances_all_tasks_exactly_one_step(self):
        workflow = self.workflow()
        payment, advanced = self.advance(self.form(), workflow)
        self.assertEqual(payment.status, '已提交')
        self.assertEqual(advanced, ['OA-001 → 付款部门审核', 'OA-002 → 付款部门审核'])
        self.assertEqual(list(Order.objects.values_list('current_position', flat=True)), [1, 1])
        self.assertEqual(Task.objects.filter(status='completed').count(), 2)
        self.assertEqual(Task.objects.filter(status='pending', position=1).count(), 2)
        self.assertEqual(workflow.complete_task.call_count, 2)
        self.assertIs(workflow.complete_task.call_args.kwargs['actor'], self.actor)

    @override_settings(TIME_ZONE='Asia/Shanghai')
    def test_approval_comments_persist_payment_validation_and_each_orders_transition(self):
        order = Order.objects.get(number='OA-002')
        order.steps_snapshot[1]['name'] = '第二工单付款审核'
        order.save()
        operated_at = datetime(2026, 11, 10, 2, 3, 4, tzinfo=datetime_timezone.utc)
        with patch.object(service.timezone, 'now', return_value=operated_at):
            self.advance(self.form(), self.workflow())
        comments = {Order.objects.get(pk=task.order_id).number: task.comment
                    for task in Task.objects.filter(status='completed')}
        for number, comment in comments.items():
            self.assertTrue(comment.startswith('付款已提交，校验通过，自动流转。\n\n'))
            self.assertIn('付款编号：付款 OA-001、OA-002\n', comment)
            self.assertIn('付款金额：100.00 元\n', comment)
            self.assertIn('关联工单：共 2 条，编号均已对应\n', comment)
            self.assertIn('工单状态：全部处于付款申请阶段\n', comment)
            self.assertIn('工单金额合计：100.00 元\n', comment)
            self.assertIn('操作人：张三\n', comment)
            self.assertIn('操作时间：2026-11-10 10:03:04', comment)
        self.assertIn('本次流转：生成付款 → 付款部门审核\n', comments['OA-001'])
        self.assertIn('本次流转：生成付款 → 第二工单付款审核\n', comments['OA-002'])

    def test_comment_uses_username_when_full_name_is_empty(self):
        self.actor.get_full_name = lambda: '  '
        self.advance(self.form(), self.workflow())
        for task in Task.objects.filter(status='completed'):
            self.assertIn('操作人：zhangsan\n', task.comment)

    def test_comment_describes_workflow_completion_for_last_step(self):
        order = Order.objects.first()
        order.current_position = len(order.steps_snapshot) - 1
        comment = service.payment_submission_comment(
            self.payment, order, 2, Decimal('100'), self.actor, service.timezone.now(),
        )
        self.assertIn('本次流转：付款部门审核 → 流程完成\n', comment)

    def test_task_failure_rolls_back_payment_and_all_prior_advances(self):
        for permission in (False, True):
            with self.subTest(permission=permission):
                workflow = self.workflow(fail_number='OA-002', permission=permission)
                with self.assertRaises(PermissionDenied if permission else ValidationError):
                    self.advance(self.form(), workflow)
                self.payment.refresh_from_db()
                self.assertEqual(self.payment.status, '计划')
                self.assertEqual(list(Order.objects.values_list('current_position', flat=True)), [0, 0])
                self.assertEqual(Task.objects.filter(status='completed').count(), 0)
                self.assertFalse(Task.objects.exclude(comment='').exists())

    def test_existing_submitted_payment_never_advances_twice(self):
        self.advance(self.form(), self.workflow())
        self.payment.refresh_from_db()
        workflow = self.workflow()
        _, advanced = self.advance(self.form(), workflow)
        self.assertEqual(advanced, [])
        workflow.complete_task.assert_not_called()

    def test_task_already_handled_blocks_entire_submission(self):
        Task.objects.filter(order_id=Order.objects.get(number='OA-002').pk).update(status='completed')
        with self.assertRaisesRegex(ValidationError, '没有可推进'):
            self.advance(self.form(), self.workflow())
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, '计划')
        self.assertEqual(list(Order.objects.values_list('current_position', flat=True)), [0, 0])

    def test_revalidation_blocks_changed_order_before_saving(self):
        form = self.form()
        self.assertTrue(form.is_valid(), form.errors)
        Order.objects.filter(number='OA-002').update(stage='acceptance')
        with self.assertRaisesRegex(ValidationError, '未处于付款申请阶段'):
            service.save_payment_and_advance(form.instance, form.save, self.actor)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, '计划')

    def edit_view(self):
        class AbortRequest(Exception):
            pass

        class NativeEditView:
            form = PaymentForm

            def post(view, request, *args, **kwargs):
                form = view.form(data=request.data, instance=self.payment)
                if not form.is_valid():
                    return {'errors': form.errors}
                try:
                    with transaction.atomic():
                        obj = form.save()
                        if getattr(request, 'reject_saved_object', False):
                            raise AbortRequest('Object permission denied')
                    return {'object': obj}
                except AbortRequest as exc:
                    return {'error': str(exc)}

        tree = ast.parse((ROOT / 'netbox_contract/views.py').read_text(encoding='utf-8'))
        view_class = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                          and node.name == 'InvoiceEditView')
        post = next(node for node in view_class.body if isinstance(node, ast.FunctionDef) and node.name == 'post')
        post.body = [node for node in post.body if not isinstance(node, ast.ImportFrom)]
        extracted = ast.parse('class InvoiceEditView(NativeEditView):\n    pass')
        extracted.body[0].body = [post]
        messages = Mock()
        namespace = {'NativeEditView': NativeEditView, 'save_payment_and_advance': service.save_payment_and_advance,
                     'ValidationError': ValidationError, 'PermissionDenied': PermissionDenied,
                     'AbortRequest': AbortRequest, 'transaction': transaction, 'messages': messages}
        exec(compile(ast.fix_missing_locations(extracted), '<InvoiceEditView>', 'exec'), namespace)
        return namespace['InvoiceEditView'](), messages

    def post_payment(self, view, workflow, **options):
        payment_status = options.pop('payment_status', '已提交')
        request = SimpleNamespace(user=self.actor, data=self.form(status=payment_status).data, **options)
        with patch.object(service, 'import_module', return_value=workflow), patch.object(
            service.apps, 'get_app_config', return_value=SimpleNamespace(name='netbox_oa'),
        ):
            return view.post(request)

    def test_edit_view_uses_standard_success_message_after_commit(self):
        view, messages = self.edit_view()
        with transaction.atomic():
            result = self.post_payment(view, self.workflow())
            self.assertIn('object', result)
            messages.success.assert_not_called()
        messages.success.assert_called_once()
        summary = messages.success.call_args.args[1]
        self.assertIn('付款已提交，已推进 2 条工单', summary)
        self.assertIn('OA-001 → 付款部门审核', summary)
        self.assertIn('OA-002 → 付款部门审核', summary)

    def test_edit_view_failure_reports_error_without_success_toast(self):
        view, messages = self.edit_view()
        result = self.post_payment(view, self.workflow(fail_number='OA-002'))
        self.assertIn('付款未提交，工单流程未变更', result['error'])
        self.assertIn('缺少用印扫描件', result['error'])
        messages.success.assert_not_called()
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, '计划')

    def test_outer_permission_failure_discards_success_message_and_workflow_changes(self):
        view, messages = self.edit_view()
        result = self.post_payment(view, self.workflow(), reject_saved_object=True)
        self.assertIn('error', result)
        messages.success.assert_not_called()
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, '计划')
        self.assertEqual(list(Order.objects.values_list('current_position', flat=True)), [0, 0])

    def form(self, **overrides):
        data = {'number': self.payment.number, 'status': '已提交', 'amount': '100',
                'template': False, 'contracts': [self.contract.pk]}
        data.update(overrides)
        return PaymentForm(data=data, instance=self.payment)

    def assert_blocked(self, form, message):
        self.assertFalse(form.is_valid())
        self.assertIn(message, str(form.errors['status']))
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, '计划')

    def test_valid_multiple_orders_can_be_submitted(self):
        form = self.form()
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, '已提交')

    def test_amount_mismatch_blocks_save(self):
        self.assert_blocked(self.form(amount='101'), '金额合计 100.00 不一致')

    def test_missing_title_order_blocks_even_when_amount_and_stages_match(self):
        self.assert_blocked(self.form(number='付款 OA-001、OA-002、Y-GD2611K63E'),
                            '未找到对应工单：Y-GD2611K63E')

    def test_all_regex_extracted_numbers_must_exist_in_selected_contracts(self):
        self.order('Y-GD2611K63E', '0')
        self.order('Y-GD2611W01A', '0')
        form = self.form(number='付款 OA-001、OA-002、Y-GD2611K63E、y-gd2611w01a')
        self.assertTrue(form.is_valid(), form.errors)
        form.save()

    def test_order_in_another_contract_does_not_satisfy_title_reference(self):
        self.order('Y-GD2611K63E', '0', contract=Contract.objects.create())
        self.assert_blocked(self.form(number='付款 OA-001、OA-002、Y-GD2611K63E'),
                            '未找到对应工单：Y-GD2611K63E')

    def test_multiple_missing_numbers_are_reported_once_in_title_order(self):
        form = self.form(number='OA-001、OA-002、Y-GD2611K63E、Y-GD2611W01A、y-gd2611k63e')
        self.assert_blocked(form, '未找到对应工单：Y-GD2611K63E、Y-GD2611W01A。')

    def test_any_wrong_stage_blocks_save(self):
        Order.objects.filter(number='OA-002').update(stage='acceptance')
        self.assert_blocked(self.form(), '1 条服务工单未处于付款申请阶段')

    def test_both_failures_are_reported(self):
        Order.objects.update(stage='ordering')
        form = self.form(amount='99')
        self.assertFalse(form.is_valid())
        self.assertIn('金额合计', str(form.errors))
        self.assertIn('2 条服务工单未处于付款申请阶段', str(form.errors))

    def test_no_matches_and_empty_contract_selection_block_save(self):
        self.assert_blocked(self.form(number='无工单编号'), '未匹配到服务工单')
        self.assert_blocked(self.form(contracts=[]), '未匹配到服务工单')

    def test_latest_acceptance_amount_is_used(self):
        order = Order.objects.get(number='OA-001')
        Document.objects.create(order_id=order.pk, version=2, form_data={'settlement_amount': '50'})
        self.assert_blocked(self.form(), '金额合计 110.00 不一致')

    def test_removed_or_missing_latest_acceptance_blocks_save(self):
        from django.utils import timezone
        order = Order.objects.get(number='OA-001')
        latest = Document.objects.create(order_id=order.pk, version=2,
                                         form_data={'settlement_amount': '40'}, removed_at=timezone.now())
        self.assert_blocked(self.form(), '缺少有效验收金额')
        latest.removed_at = None
        latest.form_data = {}
        latest.save()
        self.assert_blocked(self.form(), '缺少有效验收金额')

    def test_pending_contracts_replace_stored_contracts(self):
        other = Contract.objects.create()
        self.order('OA-001', '100', contract=other)
        form = self.form(contracts=[other.pk])
        self.assertTrue(form.is_valid(), form.errors)
        self.assert_blocked(self.form(contracts=[self.contract.pk, other.pk]), '金额合计 200.00 不一致')

    def test_matching_orders_in_unrelated_contract_are_excluded(self):
        self.order('OA-001', '500', contract=Contract.objects.create(), stage='ordering')
        form = self.form()
        self.assertTrue(form.is_valid(), form.errors)

    def test_partial_update_uses_existing_contracts_and_amount(self):
        self.payment.status = '已提交'
        self.payment.full_clean()
        Order.objects.filter(number='OA-002').update(stage='ordering')
        with self.assertRaisesRegex(ValidationError, '未处于付款申请阶段'):
            self.payment.full_clean()

    def test_other_statuses_templates_and_existing_submitted_are_unchanged(self):
        Order.objects.update(stage='ordering')
        for status in ('计划', '已取消'):
            form = self.form(status=status)
            self.assertTrue(form.is_valid(), form.errors)
        form = self.form(template=True)
        self.assertTrue(form.is_valid(), form.errors)
        Payment.objects.filter(pk=self.payment.pk).update(status='已提交')
        form = self.form()
        self.assertTrue(form.is_valid(), form.errors)

    def test_new_submitted_payment_validates_pending_contracts(self):
        form = PaymentForm(data={'number': self.payment.number, 'status': '已提交', 'amount': '100',
                                 'template': False, 'contracts': [self.contract.pk]})
        self.assertTrue(form.is_valid(), form.errors)
        form.save()

    def test_missing_oa_prevents_submission(self):
        with patch.object(service.apps, 'is_installed', return_value=False):
            self.assert_blocked(self.form(), '未启用服务工单插件')

    def test_daily_payment_without_orders_saves_status_without_oa(self):
        for status in ('已提交', '已支付'):
            with self.subTest(status=status), patch.object(
                service.apps, 'is_installed', return_value=False,
            ), patch.object(service.apps, 'get_model') as get_model:
                workflow = self.workflow()
                _, advanced = self.advance(
                    self.form(number='日常2026.8.1-10.31服务费', status=status),
                    workflow,
                )
                self.payment.refresh_from_db()
                self.assertEqual(self.payment.status, status)
                self.assertEqual(advanced, [])
                get_model.assert_not_called()
                workflow.complete_task.assert_not_called()

    def test_daily_payment_skips_invalid_matching_orders_and_leaves_tasks_unchanged(self):
        Order.objects.update(stage='acceptance')
        Document.objects.all().delete()
        for status in ('已提交', '已支付'):
            with self.subTest(status=status):
                workflow = self.workflow()
                _, advanced = self.advance(self.form(
                    number='日常 OA-001、OA-002、Y-GD2611K63E', status=status, amount='999',
                ), workflow)
                self.payment.refresh_from_db()
                self.assertEqual(self.payment.status, status)
                self.assertEqual(advanced, [])
                workflow.complete_task.assert_not_called()
                self.assertEqual(list(Order.objects.values_list('current_position', flat=True)), [0, 0])
                self.assertEqual(Task.objects.filter(status='pending', comment='').count(), 2)

    def test_daily_word_inside_number_does_not_exempt_payment(self):
        for status in ('已提交', '已支付'):
            with self.subTest(status=status):
                self.assert_blocked(self.form(number='付款日常服务费', status=status), '未匹配到服务工单')

    def reach_final_payment(self):
        for order in Order.objects.all():
            order.steps_snapshot.append({'key': 'payment_eip', 'stage': 'payment', 'name': '付款'})
            order.current_position = len(order.steps_snapshot) - 1
            order.save()
            Task.objects.filter(order_id=order.pk).delete()
            Task.objects.create(order_id=order.pk, position=order.current_position)
        Payment.objects.filter(pk=self.payment.pk).update(status='已提交')
        self.payment.refresh_from_db()

    def test_paid_completes_all_orders_and_records_paid_comment_and_reference(self):
        self.reach_final_payment()
        workflow = self.workflow()
        _, advanced = self.advance(self.form(status='已支付'), workflow)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, '已支付')
        self.assertEqual(advanced, ['OA-001 → 流程完成', 'OA-002 → 流程完成'])
        self.assertEqual(Order.objects.filter(status='completed').count(), 2)
        self.assertEqual(Task.objects.filter(status='pending').count(), 0)
        for task in Task.objects.all():
            self.assertIn('付款已支付，校验通过', task.comment)
            self.assertIn('本次流转：付款 → 流程完成', task.comment)
            self.assertIn(f'NetBox付款记录 #{self.payment.pk}（已支付）', task.external_reference)

    def test_paid_does_not_skip_unfinished_approval_nodes(self):
        with self.assertRaisesRegex(ValidationError, '尚未到最后的付款环节'):
            self.advance(self.form(status='已支付'), self.workflow())
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, '计划')
        self.assertFalse(Task.objects.filter(status='completed').exists())

    def test_paid_failure_rolls_back_all_order_completions(self):
        self.reach_final_payment()
        with self.assertRaises(ValidationError):
            self.advance(self.form(status='已支付'), self.workflow(fail_number='OA-002'))
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, '已提交')
        self.assertEqual(Order.objects.filter(status='active').count(), 2)
        self.assertEqual(Task.objects.filter(status='pending').count(), 2)

    def test_paid_repeat_save_never_completes_tasks_again(self):
        self.reach_final_payment()
        self.advance(self.form(status='已支付'), self.workflow())
        self.payment.refresh_from_db()
        workflow = self.workflow()
        _, advanced = self.advance(self.form(status='已支付'), workflow)
        self.assertEqual(advanced, [])
        workflow.complete_task.assert_not_called()

    def test_paid_standard_toast_reports_completed_orders(self):
        self.reach_final_payment()
        view, messages = self.edit_view()
        result = self.post_payment(view, self.workflow(), payment_status='已支付')
        self.assertIn('object', result)
        self.assertIn('付款已支付，已完成 2 条工单', messages.success.call_args.args[1])
        self.assertIn('OA-001 → 流程完成', messages.success.call_args.args[1])

    def test_paid_failure_shows_correct_status_and_no_success_toast(self):
        self.reach_final_payment()
        view, messages = self.edit_view()
        result = self.post_payment(view, self.workflow(fail_number='OA-002'), payment_status='已支付')
        self.assertIn('付款未确认已支付', result['error'])
        messages.success.assert_not_called()

    def test_paid_still_checks_amount_and_missing_numbers(self):
        self.reach_final_payment()
        for data, message in [({'amount': '101'}, '金额合计'),
                              ({'number': 'OA-001、OA-002、Y-GD2611K63E'}, '未找到对应工单')]:
            form = self.form(status='已支付', **data)
            self.assertFalse(form.is_valid())
            self.assertIn(message, str(form.errors))

    def test_real_invoice_model_calls_shared_validator(self):
        tree = ast.parse((ROOT / 'netbox_contract/models.py').read_text(encoding='utf-8'))
        invoice = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Invoice')
        clean = next(node for node in invoice.body if isinstance(node, ast.FunctionDef) and node.name == 'clean')
        self.assertIn('validate_payment_submission(self)', ast.unparse(clean))


if __name__ == '__main__':
    unittest.main()
