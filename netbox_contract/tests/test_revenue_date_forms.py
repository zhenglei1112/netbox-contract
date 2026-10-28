from pathlib import Path
import subprocess
import sys


def test_all_revenue_maintenance_dates_have_localized_pickers():
    script = Path(__file__).resolve().parents[2] / 'testing/check_revenue_date_forms.py'
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
