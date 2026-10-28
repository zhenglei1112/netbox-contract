from django.contrib.auth import get_user_model
from django.http import QueryDict
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse
from netbox.object_actions import BulkEdit, BulkRename
from utilities.forms.fields import DynamicModelChoiceField

from netbox_contract.filtersets import RevenueCustomerFilterSet
from netbox_contract.forms import (
    RevenueCustomerBulkEditForm,
    RevenueCustomerFilterForm,
    RevenueCustomerForm,
)
from netbox_contract.models import RevenueCustomer
from netbox_contract.views import (
    RevenueCustomerBulkEditView,
    RevenueCustomerBulkRenameView,
    RevenueCustomerListView,
)


class RevenueCustomerOwnerFormTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.sales = user_model.objects.create_user(username='customer-sales')
        cls.business = user_model.objects.create_user(username='customer-business')

    def form_data(self, **overrides):
        return {
            'name': '人员选择测试客户',
            'usci': 'OWNER-FORM-TEST',
            'customer_type': 'enterprise',
            'sales_owner': self.sales.username,
            'business_owner': self.business.username,
            **overrides,
        }

    def test_save_and_edit_selected_users(self):
        form = RevenueCustomerForm(data=self.form_data())
        self.assertTrue(form.is_valid(), form.errors)
        customer = form.save()
        customer.refresh_from_db()
        self.assertEqual(customer.sales_owner, self.sales.username)
        self.assertEqual(customer.business_owner, self.business.username)

        edit_form = RevenueCustomerForm(instance=customer)
        for name, user in (('sales_owner', self.sales), ('business_owner', self.business)):
            field = edit_form.fields[name]
            self.assertIsInstance(field, DynamicModelChoiceField)
            self.assertTrue(field.required)
            self.assertEqual(field.to_field_name, 'username')
            self.assertEqual(field.widget.attrs['ts-value-field'], 'username')
            self.assertEqual(edit_form[name].value(), user.username)
            self.assertIn(user.username, str(edit_form[name]))

        updated = RevenueCustomerForm(
            data=self.form_data(sales_owner=self.business.username), instance=customer,
        )
        self.assertTrue(updated.is_valid(), updated.errors)
        self.assertEqual(updated.save().sales_owner, self.business.username)

    def test_reject_nonexistent_users_and_empty_selections(self):
        for name in ('sales_owner', 'business_owner'):
            for value in ('', 'not-a-netbox-user'):
                with self.subTest(field=name, value=value):
                    form = RevenueCustomerForm(data=self.form_data(**{name: value}))
                    self.assertFalse(form.is_valid())
                    self.assertIn(name, form.errors)

    def test_legacy_text_requires_existing_user_selection(self):
        form = RevenueCustomerForm(data=self.form_data(sales_owner='历史销售负责人'))
        self.assertFalse(form.is_valid())
        self.assertIn('sales_owner', form.errors)

    def test_bulk_edit_action_resolves_to_customer_view(self):
        url = reverse('plugins:netbox_contract:revenuecustomer_bulk_edit')
        self.assertEqual(BulkEdit.get_url(RevenueCustomer), url)
        self.assertIs(resolve(url).func.view_class, RevenueCustomerBulkEditView)

    def test_bulk_edit_updates_only_selected_customers_and_supplied_fields(self):
        customers = [
            RevenueCustomer.objects.create(**self.form_data(
                name=f'批量编辑客户 {index}', usci=f'BULK-OWNER-{index}',
            ))
            for index in range(3)
        ]
        selected = [customer.pk for customer in customers[:2]]
        data = {'pk': selected, 'sales_owner': self.business.username}
        form = RevenueCustomerBulkEditForm(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        view = RevenueCustomerBulkEditView()
        request = RequestFactory().post('/bulk-edit/', data=data)
        view._update_objects(form, request)

        for index, customer in enumerate(customers):
            customer.refresh_from_db()
            self.assertEqual(
                customer.sales_owner,
                self.business.username if index < 2 else self.sales.username,
            )
            self.assertEqual(customer.business_owner, self.business.username)

    def test_bulk_edit_rejects_unknown_users(self):
        customer = RevenueCustomer.objects.create(**self.form_data())
        for name in ('sales_owner', 'business_owner'):
            with self.subTest(field=name):
                form = RevenueCustomerBulkEditForm(data={
                    'pk': [customer.pk], name: 'not-a-netbox-user',
                })
                self.assertFalse(form.is_valid())
                self.assertIn(name, form.errors)

    def test_bulk_rename_action_resolves_to_customer_view(self):
        url = reverse('plugins:netbox_contract:revenuecustomer_bulk_rename')
        self.assertIn(BulkRename, RevenueCustomerListView.actions)
        self.assertEqual(BulkRename.get_url(RevenueCustomer), url)
        self.assertIs(resolve(url).func.view_class, RevenueCustomerBulkRenameView)
        view = RevenueCustomerBulkRenameView()
        self.assertEqual(view.get_required_permission(), 'netbox_contract.change_revenuecustomer')

    def test_bulk_rename_preview_only_includes_selected_customers(self):
        selected = RevenueCustomer.objects.create(**self.form_data(name='原客户 A'))
        other = RevenueCustomer.objects.create(**self.form_data(name='原客户 B', usci='OTHER'))
        view = RevenueCustomerBulkRenameView()
        form = view.form(data={
            'pk': [selected.pk], 'find': '原客户', 'replace': '新客户',
        })
        self.assertTrue(form.is_valid(), form.errors)
        objects = list(view.queryset.filter(pk__in=form.cleaned_data['pk']))
        self.assertEqual(view._rename_objects(form, objects), [selected.pk])
        self.assertEqual(objects[0].new_name, '新客户 A')
        selected.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(selected.name, '原客户 A')
        self.assertEqual(other.name, '原客户 B')

    def test_bulk_rename_apply_changes_selected_customer(self):
        selected = RevenueCustomer.objects.create(**self.form_data(name='原客户 A'))
        other = RevenueCustomer.objects.create(**self.form_data(name='原客户 B', usci='OTHER'))
        self.sales.is_staff = True
        self.sales.is_superuser = True
        self.sales.save()
        self.client.force_login(self.sales)
        url = reverse('plugins:netbox_contract:revenuecustomer_bulk_rename')
        response = self.client.post(url, {
            'pk': [selected.pk], 'find': '原客户', 'replace': '新客户', '_apply': '1',
        })
        self.assertEqual(response.status_code, 302)
        selected.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(selected.name, '新客户 A')
        self.assertEqual(other.name, '原客户 B')

    def test_filter_form_covers_all_customer_business_fields(self):
        form = RevenueCustomerFilterForm()
        customer_fields = set(RevenueCustomerForm.Meta.fields) - {'tags'}
        self.assertTrue(customer_fields.issubset(form.fields))
        self.assertIn('tag', form.fields)
        self.assertTrue(customer_fields.issubset(RevenueCustomerFilterSet.base_filters))
        self.assertTrue(all(not form.fields[name].required for name in customer_fields))

    def test_customer_filters_match_business_fields(self):
        values = self.form_data(
            short_name='测试简称', finance_code='FIN-001', eip_code='EIP-001',
            address_phone='测试地址 123456', bank_account='测试银行 987654', is_risk=True,
        )
        customer = RevenueCustomer.objects.create(**values)
        RevenueCustomer.objects.create(**self.form_data(
            name='其他客户', usci='OTHER-FILTER', customer_type='operator',
            sales_owner=self.business.username, business_owner=self.sales.username,
        ))
        for name, value in values.items():
            with self.subTest(field=name):
                filters = RevenueCustomerFilterSet(data={name: value})
                self.assertTrue(filters.is_valid(), filters.errors)
                self.assertEqual(list(filters.qs), [customer])

    def test_customer_filters_combine_fields_and_support_false_risk(self):
        customer = RevenueCustomer.objects.create(**self.form_data(is_risk=False))
        RevenueCustomer.objects.create(**self.form_data(name='风险客户', usci='RISK', is_risk=True))
        filters = RevenueCustomerFilterSet(data={
            'sales_owner': self.sales.username, 'is_risk': 'false',
        })
        self.assertTrue(filters.is_valid(), filters.errors)
        self.assertEqual(list(filters.qs), [customer])
        filters = RevenueCustomerFilterSet(data={'name': customer.name, 'is_risk': 'true'})
        self.assertTrue(filters.is_valid(), filters.errors)
        self.assertFalse(filters.qs.exists())

    def test_customer_filters_accept_multiple_types_and_owners(self):
        first = RevenueCustomer.objects.create(**self.form_data())
        second = RevenueCustomer.objects.create(**self.form_data(
            name='运营商客户', usci='OPERATOR', customer_type='operator',
            sales_owner=self.business.username,
        ))
        data = QueryDict('', mutable=True)
        data.setlist('customer_type', ['enterprise', 'operator'])
        data.setlist('sales_owner', [self.sales.username, self.business.username])
        filters = RevenueCustomerFilterSet(data=data)
        self.assertTrue(filters.is_valid(), filters.errors)
        self.assertCountEqual(filters.qs, [first, second])
