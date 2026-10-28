"""Exercise the production clean method without requiring a running NetBox."""

import ast
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest


FORMS_PATH = Path(__file__).resolve().parents[1] / 'forms.py'


class RevenueBillingRuleCleanTestCase(unittest.TestCase):
    def test_type_specific_django_field_validation(self):
        script = FORMS_PATH.parents[1] / 'testing' / 'check_billing_rule_form.py'
        result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def make_form(self, data, *, parent_returns_data=False, parent_error=None):
        class ParentForm:
            def clean(self):
                self.parent_called = True
                if parent_error:
                    raise parent_error
                return self.cleaned_data if parent_returns_data else None

        tree = ast.parse(FORMS_PATH.read_text(encoding='utf-8-sig'))
        form_class = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == 'RevenueBillingRuleForm'
        )
        clean = next(
            node for node in form_class.body
            if isinstance(node, ast.FunctionDef) and node.name == 'clean'
        )
        # Compile inside a class so zero-argument super() keeps its real behavior.
        form_class.bases = [ast.Name(id='ParentForm', ctx=ast.Load())]
        form_class.body = [clean]
        module = ast.fix_missing_locations(ast.Module(body=[form_class], type_ignores=[]))
        namespace = {'ParentForm': ParentForm}
        exec(compile(module, str(FORMS_PATH), 'exec'), namespace)
        form = namespace['RevenueBillingRuleForm']()
        form.cleaned_data = data
        form.parent_called = False
        return form

    def test_infers_version_when_parent_returns_none_or_data(self):
        for parent_returns_data in (False, True):
            with self.subTest(parent_returns_data=parent_returns_data):
                version = object()
                form = self.make_form({
                    'contract_line': SimpleNamespace(contract_version=version),
                    'contract_version': None,
                }, parent_returns_data=parent_returns_data)
                self.assertIs(form.clean(), form.cleaned_data)
                self.assertIs(form.cleaned_data['contract_version'], version)
                self.assertTrue(form.parent_called)

    def test_preserves_explicit_version(self):
        selected_version = object()
        form = self.make_form({
            'contract_line': SimpleNamespace(contract_version=object()),
            'contract_version': selected_version,
        })
        self.assertIs(form.clean()['contract_version'], selected_version)

    def test_missing_or_invalid_contract_line_does_not_crash(self):
        for data in ({}, {'contract_line': None, 'contract_version': None}):
            with self.subTest(data=data):
                form = self.make_form(data.copy())
                self.assertEqual(form.clean(), data)
                self.assertTrue(form.parent_called)

    def test_missing_version_is_inferred(self):
        version = object()
        form = self.make_form({'contract_line': SimpleNamespace(contract_version=version)})
        self.assertIs(form.clean()['contract_version'], version)

    def test_parent_validation_errors_are_preserved(self):
        form = self.make_form({}, parent_error=ValueError('parent validation failed'))
        with self.assertRaisesRegex(ValueError, 'parent validation failed'):
            form.clean()
