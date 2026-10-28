from django.contrib.auth import get_user_model
from django.http import QueryDict
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse
from netbox.object_actions import BulkEdit, BulkRename
from utilities.forms.fields import DynamicModelChoiceField, DynamicModelMultipleChoiceField

from netbox_contract.filtersets import RevenueProjectFilterSet
from netbox_contract.forms import RevenueProjectBulkEditForm, RevenueProjectFilterForm, RevenueProjectForm
from netbox_contract.models import RevenueCustomer, RevenueProject
from netbox_contract.views import RevenueProjectBulkEditView, RevenueProjectBulkRenameView


class RevenueProjectUITestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user(username='project-owner')
        cls.customer = RevenueCustomer.objects.create(
            name='项目测试客户', usci='PROJECT-UI-CUSTOMER', customer_type='enterprise',
            sales_owner='sales', business_owner='business',
        )
        cls.projects = [
            RevenueProject.objects.create(
                name=f'测试项目 {index}', customer=cls.customer,
                project_manager='原项目经理', sales_owner='sales', business_owner='business',
                project_type='fiber' if index == 0 else 'rack', status='pending',
            )
            for index in range(3)
        ]

    def test_bulk_action_urls(self):
        for action, view in (
            (BulkEdit, RevenueProjectBulkEditView), (BulkRename, RevenueProjectBulkRenameView),
        ):
            with self.subTest(action=action.name):
                url = reverse(f'plugins:netbox_contract:revenueproject_{action.name}')
                self.assertEqual(action.get_url(RevenueProject), url)
                self.assertIs(resolve(url).func.view_class, view)

    def project_form_data(self, **overrides):
        return {
            'name': '用户选择测试项目', 'customer': self.customer.pk,
            'project_manager': self.owner.username, 'sales_owner': self.owner.username,
            'business_owner': self.owner.username, 'project_type': 'fiber', 'status': 'pending',
            **overrides,
        }

    def test_project_user_selections_save_and_repopulate(self):
        form = RevenueProjectForm(data=self.project_form_data())
        self.assertTrue(form.is_valid(), form.errors)
        project = form.save()
        project.refresh_from_db()
        edit = RevenueProjectForm(instance=project)
        for name in ('project_manager', 'sales_owner', 'business_owner'):
            with self.subTest(field=name):
                self.assertEqual(getattr(project, name), self.owner.username)
                self.assertIsInstance(edit.fields[name], DynamicModelChoiceField)
                self.assertTrue(edit.fields[name].required)
                self.assertEqual(edit[name].value(), self.owner.username)
                self.assertIn(self.owner.username, str(edit[name]))
                self.assertEqual(edit.fields[name].widget.attrs['ts-value-field'], 'username')

    def test_project_user_selections_reject_empty_or_unknown_values(self):
        for name in ('project_manager', 'sales_owner', 'business_owner'):
            for value in ('', 'unknown-user'):
                with self.subTest(field=name, value=value):
                    form = RevenueProjectForm(data=self.project_form_data(**{name: value}))
                    self.assertFalse(form.is_valid())
                    self.assertIn(name, form.errors)

    def test_bulk_edit_all_three_users(self):
        names = ('project_manager', 'sales_owner', 'business_owner')
        data = {'pk': [self.projects[0].pk], **dict.fromkeys(names, self.owner.username)}
        form = RevenueProjectBulkEditForm(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        RevenueProjectBulkEditView()._update_objects(
            form, RequestFactory().post('/bulk-edit/', data=data),
        )
        self.projects[0].refresh_from_db()
        for name in names:
            self.assertEqual(getattr(self.projects[0], name), self.owner.username)
            self.assertIsInstance(
                RevenueProjectFilterForm().fields[name], DynamicModelMultipleChoiceField,
            )

    def test_bulk_edit_preserves_blank_fields_and_unselected_projects(self):
        data = {
            'pk': [project.pk for project in self.projects[:2]],
            'sales_owner': self.owner.username, 'status': 'in_progress',
        }
        form = RevenueProjectBulkEditForm(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        RevenueProjectBulkEditView()._update_objects(
            form, RequestFactory().post('/bulk-edit/', data=data),
        )
        for index, project in enumerate(self.projects):
            project.refresh_from_db()
            self.assertEqual(project.sales_owner, self.owner.username if index < 2 else 'sales')
            self.assertEqual(project.status, 'in_progress' if index < 2 else 'pending')
            self.assertEqual(project.project_manager, '原项目经理')
            self.assertEqual(project.business_owner, 'business')
            self.assertEqual(project.customer, self.customer)
            self.assertEqual(project.accumulated_receivable, 0)

    def test_filter_form_covers_all_business_fields(self):
        form = RevenueProjectFilterForm()
        fields = set(RevenueProjectForm.Meta.fields) - {'tags'}
        self.assertTrue(fields.issubset(form.fields))
        self.assertTrue(fields.issubset(RevenueProjectFilterSet.base_filters))
        self.assertIn('tag', form.fields)
        self.assertTrue(all(not form.fields[name].required for name in fields))

    def test_filter_each_business_field(self):
        project = self.projects[0]
        for name in set(RevenueProjectForm.Meta.fields) - {'tags'}:
            value = getattr(project, name)
            if name == 'customer':
                value = value.pk
            with self.subTest(field=name):
                filters = RevenueProjectFilterSet(data={name: value})
                self.assertTrue(filters.is_valid(), filters.errors)
                self.assertIn(project, filters.qs)

    def test_filter_multiple_choices_and_combined_amount(self):
        data = QueryDict('', mutable=True)
        data.setlist('project_type', ['fiber', 'rack'])
        data.setlist('customer', [str(self.customer.pk)])
        data['accumulated_receivable'] = '0.00'
        filters = RevenueProjectFilterSet(data=data)
        self.assertTrue(filters.is_valid(), filters.errors)
        self.assertCountEqual(filters.qs, self.projects)

    def test_totals_are_not_editable_in_forms_or_api(self):
        from netbox_contract.api.serializers import RevenueProjectSerializer
        names = ('accumulated_receivable', 'accumulated_invoice', 'accumulated_receipt')
        form = RevenueProjectForm(data=self.project_form_data(**dict.fromkeys(names, '999')))
        self.assertTrue(form.is_valid(), form.errors)
        project = form.save()
        for name in names:
            self.assertNotIn(name, form.fields)
            self.assertNotIn(name, RevenueProjectBulkEditForm().fields)
            self.assertTrue(RevenueProjectSerializer().fields[name].read_only)
            self.assertEqual(getattr(project, name), 0)

    def test_bulk_rename_preview_and_apply(self):
        self.owner.is_superuser = True
        self.owner.is_staff = True
        self.owner.save()
        self.client.force_login(self.owner)
        url = reverse('plugins:netbox_contract:revenueproject_bulk_rename')
        data = {'pk': [self.projects[0].pk], 'find': '测试', 'replace': '已改名'}
        response = self.client.post(url, {**data, '_preview': '1'})
        self.assertEqual(response.status_code, 200)
        self.projects[0].refresh_from_db()
        self.assertEqual(self.projects[0].name, '测试项目 0')
        response = self.client.post(url, {**data, '_apply': '1'})
        self.assertEqual(response.status_code, 302)
        self.projects[0].refresh_from_db()
        self.projects[1].refresh_from_db()
        self.assertEqual(self.projects[0].name, '已改名项目 0')
        self.assertEqual(self.projects[1].name, '测试项目 1')

    def test_detail_hides_panel_counts_and_keeps_amount_summary(self):
        self.owner.is_superuser = True
        self.owner.save()
        self.client.force_login(self.owner)
        response = self.client.get(self.projects[0].get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['hide_revenue_panel_counts'])
        self.assertEqual(len(response.context['revenue_summary_cards']), 3)
        for panel in response.context['revenue_related_panels']:
            self.assertNotContains(
                response,
                f'<h5 class="card-header">{panel["title"]} <span class="badge',
            )
