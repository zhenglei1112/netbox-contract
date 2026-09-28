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
    def test_0058_migrates_existing_data_without_assuming_primary_key_one(self):
        script = MIGRATIONS_DIR.parents[1] / 'testing' / 'check_revenue_migration_0058.py'
        for scenario in ('populated', 'empty', 'ambiguous'):
            with self.subTest(scenario=scenario):
                result = subprocess.run([sys.executable, str(script), scenario],
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_revenue_migrations_do_not_require_newer_netbox_extras_migrations(self):
        expected_dependencies = {
            "0048_revenuebillingrule_revenuecontract_and_more.py": [
                ("netbox_contract", "0047_alter_contract_external_party_object_type"),
            ],
            "0053_revenuereceivableplan_revenuereceivableplanversion_and_more.py": [
                ("netbox_contract", "0052_remove_revenue_adjustment"),
            ],
            "0058_remove_revenue_receivable_plan_and_upgrade_billing_rules.py": [
                ("netbox_contract", "0057_revenuereceivablebill_coordination_status"),
            ],
        }

        for migration_name, expected in expected_dependencies.items():
            with self.subTest(migration=migration_name):
                self.assertEqual(get_dependencies(migration_name), expected)


if __name__ == "__main__":
    unittest.main()
