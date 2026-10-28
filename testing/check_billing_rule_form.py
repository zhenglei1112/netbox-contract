"""Exercise production billing form methods with real Django field validation."""

import ast
from pathlib import Path
import runpy
from types import SimpleNamespace

from django import forms
from django.conf import settings
from django.http import QueryDict


ROOT = Path(__file__).resolve().parents[1]
settings.configure(USE_I18N=False, SECRET_KEY='billing-form-check')
policy = runpy.run_path(str(ROOT / 'netbox_contract/billing_rule_fields.py'))
rules = policy['BILLING_RULE_FIELDS']


def parent_clean(self):
    forms.Form.clean(self)
    # NetBox's validation mixins return None on the normal path.


fields = {
    'rule_type': forms.ChoiceField(choices=[(t, t) for t in policy['BILLING_RULE_TYPES']]),
    'contract_line': forms.Field(required=False),
    'contract_version': forms.Field(required=False),
    'unit_price': forms.DecimalField(required=False),
    'quantity': forms.DecimalField(required=False),
    'payment_term_days': forms.IntegerField(initial=30),
    'clean': parent_clean,
}
for name in rules:
    if name == 'billing_cycle_mode':
        fields[name] = forms.ChoiceField(choices=[('calendar', '自然周期'), ('anniversary', '对日')], required=False)
    elif name == 'is_month_end':
        fields[name] = forms.BooleanField(required=False)
    elif name in ('valid_from', 'valid_to', 'receivable_date'):
        fields[name] = forms.DateField(required=False)
    elif name in ('billing_month_offset', 'bill_generation_day'):
        fields[name] = forms.IntegerField(required=False)
    elif name in ('fixed_amount', 'milestone_percentage', 'total_cap_amount', 'unit_price', 'quantity'):
        fields[name] = forms.DecimalField(required=False)
    else:
        fields[name] = forms.CharField(required=False)
Parent = type('Parent', (forms.Form,), fields)
tree = ast.parse((ROOT / 'netbox_contract/forms.py').read_text(encoding='utf-8-sig'))
node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'RevenueBillingRuleForm')
node.bases = [ast.Name(id='Parent', ctx=ast.Load())]
node.body = [n for n in node.body if isinstance(n, ast.FunctionDef)]
# This fixture isolates the billing-type policy. The pricing-specific setup is
# exercised with production models by check_engineering_pricing.py.
for method in node.body:
    method.body = [n for n in method.body if not (
        isinstance(n, ast.ImportFrom) and n.module == 'services.revenue_pricing_forms'
    ) and not (
        isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
        and getattr(n.value.func, 'id', '') == 'configure_rule_form'
    )]
namespace = {**policy, 'Parent': Parent}
exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), '<billing-form>', 'exec'), namespace)
Form = namespace['RevenueBillingRuleForm']


def data_for(rule_type):
    return {
        'rule_type': rule_type, 'billing_cycle': 'month', 'billing_direction': 'postpay',
        'billing_cycle_mode': 'anniversary',
        'bill_generation_day': '25', 'billing_month_offset': '0', 'is_month_end': True,
        'proration_rule': 'actual_days', 'rounding_precision': '2',
        'receivable_date': '2026-02-15',
         'fixed_amount': '500',
        'milestone_percentage': '50', 'total_cap_amount': '1000',
        'valid_from': '2026-01-01', 'valid_to': '2026-12-31', 'payment_term_days': '30',
    }


for rule_type in policy['BILLING_RULE_TYPES']:
    # Both add and edit-shaped forms, including QueryDict and field prefixes.
    for prefix in (None, 'quickadd'):
        data = QueryDict('', mutable=True)
        for name, value in data_for(rule_type).items():
            data[f'{prefix}-{name}' if prefix else name] = value
        original = data.copy()
        form = Form(data=data, prefix=prefix)
        assert form.is_valid(), form.errors.as_data()
        assert data == original, 'Do not mutate the caller\'s POST data'
        for name, (types, required, inactive) in rules.items():
            assert form.fields[name].required == (required and rule_type in types), (rule_type, name)
            if rule_type not in types:
                assert form.cleaned_data[name] == inactive, (rule_type, name, form.cleaned_data[name])
        for name, (types, required, inactive) in rules.items():
            if required and rule_type in types:
                missing = data_for(rule_type)
                missing.pop(name)
                invalid_form = Form(data=missing)
                assert not invalid_form.is_valid(), (rule_type, name)
                assert name in invalid_form.errors, (rule_type, name)
    # Inapplicable fields must be normalized even when their old input is malformed.
    dirty = data_for(rule_type)
    for name, (types, _, _) in rules.items():
        if rule_type not in types:
            dirty[name] = 'invalid-stale-value'
    form = Form(data=dirty)
    assert form.is_valid(), form.errors.as_data()

    edit = Form(initial=data_for(rule_type))
    assert edit['rule_type'].value() == rule_type
    for name, (types, required, _) in rules.items():
        assert edit.fields[name].required == (required and rule_type in types)

version = object()
form = Form(data={**data_for('milestone'), 'contract_line': SimpleNamespace(contract_version=version)})
assert form.is_valid(), form.errors.as_data()
assert form.cleaned_data['contract_version'] is version
assert Form()['proration_rule'].value() == 'actual_days'
assert Form()['rounding_precision'].value() == '2'
assert Form()['billing_cycle_mode'].value() == 'calendar'
old_client = data_for('recurring')
old_client.pop('billing_cycle_mode')
form = Form(data=old_client)
assert form.is_valid() and form.cleaned_data['billing_cycle_mode'] == 'calendar'
invalid_mode = Form(data={**data_for('recurring'), 'billing_cycle_mode': 'invalid'})
assert not invalid_mode.is_valid() and 'billing_cycle_mode' in invalid_mode.errors
invalid = Form(data={**data_for('unknown'), 'receivable_date': 'bad'})
assert not invalid.is_valid()
assert 'rule_type' in invalid.errors
assert 'receivable_date' in invalid.errors
print('Billing form: all types, required fields, stale values, edit initials, defaults and prefixed POST passed.')
