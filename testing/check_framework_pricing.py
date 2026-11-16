"""Exercise schema, database migration, real Django JSON widget and form clean."""

# ruff: noqa: E402
import ast
import copy
import importlib
import json
from pathlib import Path
import sys
import types
import unittest

from django.conf import settings

ROOT = Path(__file__).resolve().parents[1]
settings.configure(
    USE_I18N=False,
    SECRET_KEY='framework-pricing-test',
    INSTALLED_APPS=['django.forms'],
    DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
    TEMPLATES=[
        {
            'BACKEND': 'django.template.backends.django.DjangoTemplates',
            'DIRS': [str(ROOT / 'netbox_contract/templates')],
            'APP_DIRS': True,
        }
    ],
    FORM_RENDERER='django.forms.renderers.TemplatesSetting',
    STATIC_URL='/static/',
)
import django

django.setup()
package = types.ModuleType('netbox_contract')
package.__path__ = [str(ROOT / 'netbox_contract')]
sys.modules['netbox_contract'] = package
policy = importlib.import_module('netbox_contract.framework_pricing')
widget_module = importlib.import_module('netbox_contract.pricing_widgets')
from django import forms
from django.core.exceptions import ValidationError
from django.db import connection, models
from django.db.migrations.state import ModelState, ProjectState


def priced():
    value = policy.empty_schedule()
    value['services'][0].update(unit_price='2000.00')
    return value


class ScheduleTests(unittest.TestCase):
    def test_empty_and_blank_template(self):
        policy.validate_framework_pricing({})
        policy.validate_framework_pricing(policy.empty_schedule())
        self.assertEqual(policy.empty_schedule()['services'][0]['unit_price'], None)
        value = policy.empty_schedule()
        self.assertEqual(len(value['materials']), 8)
        self.assertEqual([item['unit'] for item in value['materials']], ['km'] * 4 + ['piece'] * 4)
        self.assertTrue(all(item['unit_price'] is None and 'status' not in item for item in value['materials']))
        value['materials'][0]['unit_price'] = '100'
        self.assertIsNone(policy.empty_schedule()['materials'][0]['unit_price'])

    def test_status_removed_and_legacy_normalized(self):
        value = priced()
        value['services'][0]['status'] = 'priced'
        value['materials'] = [dict(code='M1', name='光缆', unit='km', unit_price=None, status='missing')]
        result = policy.validate_contract_pricing(value, types.SimpleNamespace(name='代维-框架', maintenance_pricing_mode='auto'))
        self.assertNotIn('status', result['services'][0])
        self.assertNotIn('status', result['materials'][0])
        self.assertEqual(result['services'][0]['unit_price'], '2000.00')
        self.assertIn('status', value['services'][0])  # Normalization does not mutate callers.
        self.assertTrue(all('status' not in item for item in policy.empty_schedule()['services']))
        policy.validate_framework_pricing(result)

    def test_profiles_and_daily_enabled(self):
        def t(name, mode='auto'):
            return types.SimpleNamespace(name=name, maintenance_pricing_mode=mode)

        self.assertEqual(policy.pricing_profile(t('代维-框架')), 'framework')
        self.assertEqual(policy.pricing_profile(t('代维-日常')), 'framework')
        self.assertEqual(policy.pricing_profile(t('维护-框架')), 'framework')
        self.assertEqual(policy.pricing_profile(t('代维-日常', 'disabled')), 'disabled')
        self.assertEqual(policy.pricing_profile(t('设备采购')), 'disabled')
        self.assertEqual(policy.pricing_profile(t('特殊分类', 'framework')), 'framework')
        self.assertEqual(policy.validate_contract_pricing(priced(), t('代维-日常')), priced())
        with self.assertRaises(ValidationError):
            policy.validate_contract_pricing(priced(), t('代维-日常', 'disabled'))
        policy.validate_contract_pricing({}, None)

    def test_invalid_values(self):
        invalid = [None, [], '', {'schema_version': 2}]
        for amount in ['NaN', 'Infinity', '-0.1', 20, True, '0.1234567']:
            value = priced()
            value['services'][0]['unit_price'] = amount
            invalid.append(value)
        value = priced()
        value['service_tax_rate'] = '6'
        invalid.append(value)
        value = priced()
        value['services'].append(copy.deepcopy(value['services'][0]))
        invalid.append(value)
        value = priced()
        value['future_key'] = 'never silently discard'
        invalid.append(value)
        value = priced()
        value['effective'].update(start_date='2026-12-01', end_date='2026-01-01')
        invalid.append(value)
        value = priced()
        value['services'][0]['method'] = 'duration'
        invalid.append(value)
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                policy.validate_framework_pricing(value)
        value = priced()
        value['services'][0]['unit_price'] = '0'
        policy.validate_framework_pricing(value)

    def test_tier_boundary_ambiguity_and_overlap(self):
        value = policy.empty_schedule()
        item = value['services'][2]
        item['tiers'] = [
            dict(label='48芯及以下', min='0', max='48', min_inclusive=True, max_inclusive=True, unit_price='4000'),
            dict(label='48-144芯', min='48', max='144', min_inclusive=True, max_inclusive=True, unit_price='4500'),
        ]
        policy.validate_framework_pricing(value)  # May preserve ambiguous original wording.
        item['boundaries_confirmed'] = True
        with self.assertRaises(ValidationError):
            policy.validate_framework_pricing(value)
        item['tiers'][1]['min_inclusive'] = False
        policy.validate_framework_pricing(value)
        item['tiers'][0]['max'] = None
        with self.assertRaises(ValidationError):
            policy.validate_framework_pricing(value)

    def test_duration_and_material_missing_not_zero(self):
        value = policy.empty_schedule()
        value['services'][8].update(base_hours='8', base_price='3000', overtime_price='375')
        value['materials'] = [
            dict(
                code='M48',
                name='光缆',
                specification='48芯',
                unit='km',
                unit_price=None,
                notes='仅乙供紧急使用',
                source='第4.3条',
            )
        ]
        policy.validate_framework_pricing(value)
        value['materials'][0]['unit_price'] = '0'
        policy.validate_framework_pricing(value)
        value['services'][8]['base_price'] = None
        with self.assertRaises(ValidationError):
            policy.validate_framework_pricing(value)

    def test_real_widget_and_prefix(self):
        class Form(forms.Form):
            maintenance_pricing = forms.JSONField(required=False, widget=widget_module.FrameworkPricingWidget())

        form = Form(initial={'maintenance_pricing': priced()}, prefix='modal')
        form.fields['maintenance_pricing'].widget.pricing_profiles = {'3': 'disabled', '4': 'framework'}
        html = str(form['maintenance_pricing'])
        self.assertEqual(html.count('id="id_modal-maintenance_pricing"'), 1)
        self.assertIn('id="id_modal-maintenance_pricing-profiles"', html)
        self.assertIn('name="modal-maintenance_pricing"', html)
        self.assertIn('framework_pricing.js', html)
        self.assertIn('framework_pricing.js?v=20261105-aligned-billing-5', html)
        self.assertIn('framework_pricing.js?v=20261105-aligned-billing-5', str(form.media))
        self.assertIn('framework_pricing.css?v=20261105-aligned-billing-5', html)
        # Production form clean handles malformed JSON, empty values, and profile mismatch.
        tree = ast.parse((ROOT / 'netbox_contract/forms.py').read_text(encoding='utf-8-sig'))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'ContractForm')
        clean = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == 'clean')
        node = ast.ClassDef(
            name='ProductionForm',
            bases=[ast.Name(id='Parent', ctx=ast.Load())],
            keywords=[],
            body=[clean],
            decorator_list=[],
        )

        class Parent(Form):
            contract_type = forms.Field(required=False)

        ns = dict(
            Parent=Parent, validate_contract_pricing=policy.validate_contract_pricing, ValidationError=ValidationError
        )
        exec(
            compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), '<production-clean>', 'exec'),
            ns,
        )
        form_class = ns['ProductionForm']
        for raw in ('bad json', '[]', 'null'):
            f = form_class(data={'maintenance_pricing': raw})
            if raw == 'null':
                self.assertTrue(f.is_valid(), f.errors)
            else:
                self.assertFalse(f.is_valid())
        legacy = priced()
        legacy['services'][0]['status'] = 'priced'
        f = form_class(data={'maintenance_pricing': json.dumps(legacy), 'contract_type': 'framework'})
        f.fields['contract_type'].clean = lambda v: types.SimpleNamespace(name='代维-框架', maintenance_pricing_mode='auto')
        self.assertTrue(f.is_valid(), f.errors)
        self.assertNotIn('status', f.cleaned_data['maintenance_pricing']['services'][0])
        f = form_class(data={'maintenance_pricing': json.dumps(priced()), 'contract_type': 'daily'})
        # The real ModelChoiceField supplies ContractType objects, emulate its cleaned result.
        f.fields['contract_type'].clean = lambda v: types.SimpleNamespace(
            name='代维-日常', maintenance_pricing_mode='auto'
        )
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.cleaned_data['maintenance_pricing'], priced())

    def test_migration_preserves_existing_and_roundtrip(self):
        state = ProjectState()
        state.add_model(
            ModelState(
                'netbox_contract',
                'Contract',
                [('id', models.AutoField(primary_key=True)), ('name', models.CharField(max_length=100))],
            )
        )
        state.add_model(
            ModelState(
                'netbox_contract',
                'ContractType',
                [('id', models.AutoField(primary_key=True)), ('name', models.CharField(max_length=100))],
            )
        )
        with connection.schema_editor() as editor:
            for name in ('Contract', 'ContractType'):
                editor.create_model(state.apps.get_model('netbox_contract', name))
        state.apps.get_model('netbox_contract', 'Contract').objects.create(name='existing')
        migration = importlib.import_module('netbox_contract.migrations.0071_contract_maintenance_pricing').Migration
        for operation in migration.operations:
            new_state = state.clone()
            operation.state_forwards('netbox_contract', new_state)
            with connection.schema_editor() as editor:
                operation.database_forwards('netbox_contract', editor, state, new_state)
            state = new_state
        Contract = state.apps.get_model('netbox_contract', 'Contract')
        contract = Contract.objects.get()
        self.assertEqual(contract.maintenance_pricing, {})
        contract.maintenance_pricing = priced()
        contract.save()
        contract.refresh_from_db()
        self.assertEqual(contract.maintenance_pricing, priced())
        legacy = priced()
        legacy['services'][0]['status'] = 'priced'
        legacy['materials'] = [dict(code='M1', name='接头盒', unit='piece', unit_price='0', status='priced')]
        contract.maintenance_pricing = legacy
        contract.save()
        migration = importlib.import_module('netbox_contract.migrations.0072_remove_maintenance_pricing_status').Migration
        for operation in migration.operations:
            with connection.schema_editor() as editor:
                operation.database_forwards('netbox_contract', editor, state, state)
        contract.refresh_from_db()
        self.assertEqual(contract.maintenance_pricing, policy.normalize_framework_pricing(legacy))
        other = Contract.objects.create(name='separate')
        self.assertEqual(other.maintenance_pricing, {})

    def test_api_partial_updates_validate_existing_schedule(self):
        from rest_framework import serializers

        tree = ast.parse((ROOT / 'netbox_contract/api/serializers.py').read_text(encoding='utf-8-sig'))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'ContractSerializer')
        method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == 'validate')
        node = ast.ClassDef(
            name='ProductionSerializer',
            bases=[ast.Name(id='Parent', ctx=ast.Load())],
            keywords=[],
            body=[method],
            decorator_list=[],
        )
        ns = dict(
            Parent=serializers.Serializer,
            validate_contract_pricing=policy.validate_contract_pricing,
            DjangoValidationError=ValidationError,
            serializers=serializers,
        )
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), '<api>', 'exec'), ns)
        instance = types.SimpleNamespace(
            maintenance_pricing=priced(),
            contract_type=types.SimpleNamespace(name='代维-框架', maintenance_pricing_mode='auto'),
        )
        serializer = ns['ProductionSerializer'](instance=instance)
        legacy = priced()
        legacy['services'][0]['status'] = 'priced'
        self.assertEqual(serializer.validate({'maintenance_pricing': legacy})['maintenance_pricing'], priced())
        self.assertEqual(serializer.validate({'name': 'only name updated'}), {'name': 'only name updated'})
        daily = types.SimpleNamespace(name='代维-日常', maintenance_pricing_mode='auto')
        self.assertEqual(serializer.validate({'contract_type': daily}), {'contract_type': daily})
        with self.assertRaises(serializers.ValidationError):
            serializer.validate(
                {'contract_type': types.SimpleNamespace(name='设备采购', maintenance_pricing_mode='auto')}
            )
        with self.assertRaises(serializers.ValidationError):
            serializer.validate({'maintenance_pricing': None})
        self.assertEqual(serializer.validate({'maintenance_pricing': {}}), {'maintenance_pricing': {}})


if __name__ == '__main__':
    unittest.main()
