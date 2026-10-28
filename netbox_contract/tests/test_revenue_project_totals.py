from pathlib import Path
import subprocess
import sys


def test_project_totals_against_real_sqlite_database():
    script = Path(__file__).resolve().parents[2] / 'testing' / 'check_project_totals.py'
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
