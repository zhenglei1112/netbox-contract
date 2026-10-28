from django.contrib.auth import get_user_model
from django.test import TestCase
from utilities.forms.fields import DynamicModelChoiceField

from netbox_contract.forms import RevenueContractForm
from netbox_contract.models import RevenueCustomer


class RevenueContractOwnerFormTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.sales = user_model.objects.create_user(username='contract-sales')
        cls.business = user_model.objects.create_user(username='contract-business')
        cls.customer = RevenueCustomer.objects.create(
            name='合同人员选择测试客户', usci='CONTRACT-OWNER-TEST',
            customer_type='enterprise', sales_owner=cls.sales.username,
            business_owner=cls.business.username,
        )

    def form_data(self, **overrides):
        return {
            'contract_code': 'OWNER-FORM-TEST', 'name': '合同人员选择测试',
            'customer': self.customer.pk, 'contract_type': 'recurring',
            'our_party': '本公司', 'customer_party': self.customer.name,
            'sign_date': '2026-01-01', 'start_date': '2026-01-01',
            'status': 'draft', 'source_system': 'REVENUE_SYS', 'sync_status': 'pending',
            'sales_owner': self.sales.username, 'business_owner': self.business.username,
            **overrides,
        }

    def test_save_edit_and_redisplay_selected_users(self):
        form = RevenueContractForm(data=self.form_data())
        self.assertTrue(form.is_valid(), form.errors)
        contract = form.save()
        contract.refresh_from_db()
        self.assertEqual(contract.sales_owner, self.sales.username)
        self.assertEqual(contract.business_owner, self.business.username)

        edit_form = RevenueContractForm(instance=contract)
        for name, user in (('sales_owner', self.sales), ('business_owner', self.business)):
            with self.subTest(field=name):
                field = edit_form.fields[name]
                self.assertIsInstance(field, DynamicModelChoiceField)
                self.assertIs(field.queryset.model, get_user_model())
                self.assertTrue(field.required)
                self.assertEqual(field.to_field_name, 'username')
                self.assertEqual(field.widget.attrs['ts-value-field'], 'username')
                self.assertEqual(edit_form[name].value(), user.username)
                self.assertIn(user.username, str(edit_form[name]))

        updated = RevenueContractForm(data=self.form_data(
            sales_owner=self.business.username, business_owner=self.sales.username,
        ), instance=contract)
        self.assertTrue(updated.is_valid(), updated.errors)
        updated.save()
        contract.refresh_from_db()
        self.assertEqual(contract.sales_owner, self.business.username)
        self.assertEqual(contract.business_owner, self.sales.username)

    def test_reject_empty_unknown_and_legacy_text_owners(self):
        for name in ('sales_owner', 'business_owner'):
            for value in ('', 'not-a-netbox-user', '历史负责人'):
                with self.subTest(field=name, value=value):
                    form = RevenueContractForm(data=self.form_data(**{name: value}))
                    self.assertFalse(form.is_valid())
                    self.assertIn(name, form.errors)
