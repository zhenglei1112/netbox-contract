"""Framework price schema and UI checks can run without a NetBox installation."""

from pathlib import Path
import shutil
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]


class FrameworkPricingTest(unittest.TestCase):
    def test_django_schema_form_api_and_migration(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / 'testing/check_framework_pricing.py')],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node is required for browser script checks')
    def test_browser_json_roundtrip(self):
        result = subprocess.run(
            ['node', str(ROOT / 'testing/check_framework_pricing.js')], capture_output=True, text=True, timeout=30
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
