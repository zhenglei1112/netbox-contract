import importlib.util
from pathlib import Path
from unittest.mock import MagicMock


SCRIPT_PATH = Path(__file__).resolve().parents[2] / 'scripts' / 'download_pipeline_contract_attachments.py'
spec = importlib.util.spec_from_file_location('download_pipeline_contract_attachments', SCRIPT_PATH)
download_pipeline_contract_attachments = importlib.util.module_from_spec(spec)
spec.loader.exec_module(download_pipeline_contract_attachments)

parse_contract_numbers = download_pipeline_contract_attachments.parse_contract_numbers
sanitize_name = download_pipeline_contract_attachments.sanitize_name
is_pipeline_department = download_pipeline_contract_attachments.is_pipeline_department
format_file_size = download_pipeline_contract_attachments.format_file_size


def test_parse_contract_numbers():
    # 英文逗号、中文逗号、分号、换行、空格混合输入
    raw_input = ' HT-001, HT-002 ， HT-003;HT-004\nHT-005\r\nHT-001   '
    result = parse_contract_numbers(raw_input)
    assert result == ['HT-001', 'HT-002', 'HT-003', 'HT-004', 'HT-005']

    # 空输入测试
    assert parse_contract_numbers('') == []
    assert parse_contract_numbers('   , , ， ') == []


def test_sanitize_name():
    assert sanitize_name('HT/2026:01*02?') == 'HT_2026_01_02'
    assert sanitize_name('..test_name..') == 'test_name'
    assert sanitize_name('') == 'unnamed'


def test_is_pipeline_department():
    # 正常管线部字符串
    mock_contract1 = MagicMock()
    mock_contract1.internal_party = '管线部'
    mock_contract1.get_internal_party_display.return_value = '管线部'
    assert is_pipeline_department(mock_contract1) is True

    # 包含管线关键字
    mock_contract2 = MagicMock()
    mock_contract2.internal_party = '管线维护组'
    mock_contract2.get_internal_party_display.side_effect = Exception('no method')
    assert is_pipeline_department(mock_contract2) is True

    # 综合部 / 非管线部
    mock_contract3 = MagicMock()
    mock_contract3.internal_party = '综合部'
    mock_contract3.get_internal_party_display.return_value = '综合部'
    assert is_pipeline_department(mock_contract3) is False


def test_format_file_size():
    assert format_file_size(500) == '500 B'
    assert format_file_size(1024) == '1.00 KB'
    assert format_file_size(1048576) == '1.00 MB'
    assert format_file_size(1073741824) == '1.00 GB'
    assert format_file_size(None) == '0 B'
