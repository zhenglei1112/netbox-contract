import subprocess
import sys
import shutil
from pathlib import Path


def test_contract_settlement_workflow():
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parents[2] / 'testing/check_revenue_settlement.py')],
        capture_output=True, text=True, encoding='utf-8', timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_settlement_form_interactions():
    import pytest

    node = shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required for settlement interaction checks')
    result = subprocess.run(
        [node, str(Path(__file__).resolve().parents[2] / 'testing/check_revenue_settlement.js')],
        capture_output=True, text=True, encoding='utf-8', timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
