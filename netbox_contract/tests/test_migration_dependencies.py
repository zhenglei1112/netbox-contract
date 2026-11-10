import ast
import unittest
import subprocess
import sys
from pathlib import Path


MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


def get_dependencies(migration_name):
    tree = ast.parse((MIGRATIONS_DIR / migration_name).read_text(encoding="utf-8"))
    migration_class = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "Migration"
    )
    dependencies = next(
        node
        for node in migration_class.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "dependencies"
            for target in node.targets
        )
    )
    return ast.literal_eval(dependencies.value)


class RevenueMigrationDependencyTest(unittest.TestCase):
    def test_0066_preserves_balances_and_rejects_unrepresentable_adjustments(self):
        script = MIGRATIONS_DIR.parents[1] / 'testing' / 'check_sla_schema.py'
        scenarios = ['empty', 'populated'] + [
            f'invalid-{model}-{kind}'
            for model in ('Bill', 'Line') for kind in ('negative', 'increase', 'amount')
        ]
        for scenario in scenarios:
            with self.subTest(scenario=scenario):
                result = subprocess.run([sys.executable, str(script), scenario],
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_0060_updates_empty_project_schema(self):
        script = MIGRATIONS_DIR.parents[1] / 'testing' / 'check_project_status_migration.py'
        for scenario in ('empty',):
            with self.subTest(scenario=scenario):
                result = subprocess.run([sys.executable, str(script), scenario],
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_0058_updates_empty_schema(self):
        script = MIGRATIONS_DIR.parents[1] / 'testing' / 'check_revenue_migration_0058.py'
        for scenario in ('empty',):
            with self.subTest(scenario=scenario):
                result = subprocess.run([sys.executable, str(script), scenario],
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_revenue_migrations_do_not_require_newer_netbox_extras_migrations(self):
        expected_dependencies = {
            "0063_revenue_billing_rule_receivable_date.py": [
                ("netbox_contract", "0062_engineering_pricing"),
            ],
            "0061_revenue_billing_cycle_mode.py": [
                ("netbox_contract", "0060_simplify_revenue_project_status"),
            ],
            "0048_revenuebillingrule_revenuecontract_and_more.py": [
                ("netbox_contract", "0047_alter_contract_external_party_object_type"),
            ],
            "0053_revenuereceivableplan_revenuereceivableplanversion_and_more.py": [
                ("netbox_contract", "0052_remove_revenue_adjustment"),
            ],
            "0058_remove_revenue_receivable_plan_and_upgrade_billing_rules.py": [
                ("netbox_contract", "0057_revenuereceivablebill_coordination_status"),
            ],
            "0059_project_totals_are_calculated.py": [
                ("netbox_contract", "0058_remove_revenue_receivable_plan_and_upgrade_billing_rules"),
            ],
            "0060_simplify_revenue_project_status.py": [
                ("netbox_contract", "0059_project_totals_are_calculated"),
            ],
        }

        for migration_name, expected in expected_dependencies.items():
            with self.subTest(migration=migration_name):
                self.assertEqual(get_dependencies(migration_name), expected)


if __name__ == "__main__":
    unittest.main()


def test_revenue_migrations_are_schema_only_except_sla_balance_conversion():
    for path in MIGRATIONS_DIR.glob('*.py'):
        if not path.name[:4].isdigit() or int(path.name[:4]) < 48:
            continue
        tree = ast.parse(path.read_text(encoding='utf-8'))
        if path.name == '0072_remove_maintenance_pricing_status.py':
            conversions = [node for node in ast.walk(tree)
                           if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                           and node.func.attr == 'RunPython']
            assert len(conversions) == 1
            assert isinstance(conversions[0].args[0], ast.Name)
            assert conversions[0].args[0].id == 'remove_item_status'
            assert not any(isinstance(node, ast.Attribute) and node.attr == 'RunSQL'
                           for node in ast.walk(tree))
            continue
        if path.name == '0066_sla_deduction_remove_adjustments.py':
            conversions = [node for node in ast.walk(tree)
                           if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                           and node.func.attr == 'RunPython']
            assert len(conversions) == 1
            assert isinstance(conversions[0].args[0], ast.Name)
            assert conversions[0].args[0].id == 'preserve_receivable_net_amounts'
            assert not any(isinstance(node, ast.Attribute) and node.attr == 'RunSQL'
                           for node in ast.walk(tree))
            continue
        assert not any(isinstance(node, ast.Attribute) and node.attr in ('RunPython', 'RunSQL')
                       for node in ast.walk(tree)), path.name
