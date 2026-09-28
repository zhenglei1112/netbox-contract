import importlib.util
import io
import os
import shutil
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import django
from django.conf import settings
import openpyxl

if not settings.configured:
    settings.configure(
        INSTALLED_APPS=[
            'django.contrib.contenttypes',
            'django.contrib.auth',
        ],
        DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
    )
    django.setup()

SCRIPT_PATH = Path(__file__).resolve().parents[1] / 'scripts' / 'download_pipeline_contract_attachments.py'
spec = importlib.util.spec_from_file_location('download_pipeline_contract_attachments', SCRIPT_PATH)
download_pipeline_contract_attachments = importlib.util.module_from_spec(spec)
spec.loader.exec_module(download_pipeline_contract_attachments)

strip_contract_number_suffix = download_pipeline_contract_attachments.strip_contract_number_suffix
sanitize_name = download_pipeline_contract_attachments.sanitize_name
is_pipeline_department = download_pipeline_contract_attachments.is_pipeline_department
get_contract_procurement_category = download_pipeline_contract_attachments.get_contract_procurement_category
format_file_size = download_pipeline_contract_attachments.format_file_size
find_contract_column_index = download_pipeline_contract_attachments.find_contract_column_index
DownloadPipelineContractAttachments = download_pipeline_contract_attachments.DownloadPipelineContractAttachments


def test_strip_contract_number_suffix():
    assert strip_contract_number_suffix('GX-HT-2026-001-1') == 'GX-HT-2026-001'
    assert strip_contract_number_suffix('GX-HT-2026-001-2') == 'GX-HT-2026-001'
    assert strip_contract_number_suffix('HT20260301-12') == 'HT20260301'
    assert strip_contract_number_suffix('HT20260301—1') == 'HT20260301'
    assert strip_contract_number_suffix('HT20260301－2') == 'HT20260301'
    assert strip_contract_number_suffix('GX-HT-2026-001') == 'GX-HT-2026-001'
    assert strip_contract_number_suffix('') == ''


def test_find_contract_column_index():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['序号', '项目名称', '合同编号', '金额'])
    assert find_contract_column_index(ws) == 3
    assert find_contract_column_index(ws, '项目名称') == 2
    assert find_contract_column_index(ws, '不存在的列') == 3  # 自动回退到合同编号


def test_is_pipeline_department():
    mock_contract1 = MagicMock()
    mock_contract1.internal_party = '管线部'
    mock_contract1.get_internal_party_display.return_value = '管线部'
    assert is_pipeline_department(mock_contract1) is True

    mock_contract2 = MagicMock()
    mock_contract2.internal_party = '综合部'
    mock_contract2.get_internal_party_display.return_value = '综合部'
    assert is_pipeline_department(mock_contract2) is False


def test_get_contract_procurement_category():
    mock_c = MagicMock()
    mock_c.custom_field_data = {'ProcurementItems': '光纤租赁'}
    grp, display = get_contract_procurement_category(mock_c)
    assert grp == '租赁类'
    assert display == '光纤租赁'

    mock_c_wh = MagicMock()
    mock_c_wh.custom_field_data = {'ProcurementItems': '线路维护'}
    grp, display = get_contract_procurement_category(mock_c_wh)
    assert grp == '服务类'
    assert display == '线路维护'


def test_script_run_with_excel_and_green_marking(monkeypatch):
    temp_dir = tempfile.mkdtemp()
    try:
        script = DownloadPipelineContractAttachments()
        script.log_info = MagicMock()
        script.log_warning = MagicMock()
        script.log_failure = MagicMock()
        script.log_success = MagicMock()

        # 1. 创建测试 Excel 文件
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['序号', '合同编号', '备注'])
        ws.append(['1', 'GX-HT-2026-001-1', '一期租赁'])
        ws.append(['2', 'WH-HT-2026-002-2', '二期维护'])
        ws.append(['3', 'ZH-HT-2026-003-1', '综合部合同'])
        ws.append(['4', 'NOT-EXIST-004-1', '不存在合同'])

        excel_io = io.BytesIO()
        wb.save(excel_io)
        excel_io.seek(0)

        # 2. 模拟合同模型
        mock_lease = MagicMock()
        mock_lease.pk = 101
        mock_lease.number = 'GX-HT-2026-001'
        mock_lease.name = '光纤租赁合同'
        mock_lease.internal_party = '管线部'
        mock_lease.get_internal_party_display.return_value = '管线部'
        mock_lease.custom_field_data = {'ProcurementItems': '光纤租赁'}

        mock_service = MagicMock()
        mock_service.pk = 102
        mock_service.number = 'WH-HT-2026-002'
        mock_service.name = '线路维护合同'
        mock_service.internal_party = '管线部'
        mock_service.get_internal_party_display.return_value = '管线部'
        mock_service.custom_field_data = {'ProcurementItems': '线路维护'}

        mock_zh = MagicMock()
        mock_zh.pk = 103
        mock_zh.number = 'ZH-HT-2026-003'
        mock_zh.name = '综合办公合同'
        mock_zh.internal_party = '综合部'
        mock_zh.get_internal_party_display.return_value = '综合部'
        mock_zh.custom_field_data = {'ProcurementItems': '其他租赁'}

        # 模拟附件
        mock_att1 = MagicMock()
        mock_att1.pk = 1
        mock_att1.name = '光纤协议'
        mock_att1.filename = '光纤协议.pdf'
        mock_att1.file.name = 'netbox_attachments/contract_101/光纤协议.pdf'
        mock_att1.file.open.return_value.__enter__.return_value = io.BytesIO(b'LEASE_FILE_DATA')

        mock_att2 = MagicMock()
        mock_att2.pk = 2
        mock_att2.name = '维护方案'
        mock_att2.filename = '维护方案.docx'
        mock_att2.file.name = 'netbox_attachments/contract_102/维护方案.docx'
        mock_att2.file.open.return_value.__enter__.return_value = io.BytesIO(b'SERVICE_FILE_DATA')

        class MockQS:
            def __init__(self, items):
                self.items = items

            def exists(self):
                return len(self.items) > 0

            def first(self):
                return self.items[0] if self.items else None

            def __iter__(self):
                return iter(self.items)

        def mock_filter(number=None, number__iexact=None):
            num = number or number__iexact
            if num == 'GX-HT-2026-001':
                return MockQS([mock_lease])
            elif num == 'WH-HT-2026-002':
                return MockQS([mock_service])
            elif num == 'ZH-HT-2026-003':
                return MockQS([mock_zh])
            return MockQS([])

        mock_contract_model = MagicMock()
        mock_contract_model.objects.filter = mock_filter
        monkeypatch.setattr(download_pipeline_contract_attachments, 'Contract', mock_contract_model)

        def mock_get_attachments(contract):
            if contract == mock_lease:
                return [mock_att1]
            elif contract == mock_service:
                return [mock_att2]
            return []

        monkeypatch.setattr(
            download_pipeline_contract_attachments,
            'get_contract_attachments',
            mock_get_attachments,
        )

        run_data = {
            'excel_file': excel_io,
            'contract_col_name': '合同编号',
            'export_path': temp_dir,
            'create_zip': True,
        }

        report = script.run(run_data, commit=False)

        # 3. 校验报告输出
        assert 'Excel数据总行数**：4 行' in report
        assert '成功匹配并标记绿色行数**：2 行' in report
        assert '符合条件独立合同数**：2 份' in report
        assert '导出附件总数**：2 个' in report

        # 4. 校验生成的 Excel 文件中的绿色高亮填充
        processed_files = [f for f in os.listdir(temp_dir) if f.startswith('processed_contracts_')]
        assert len(processed_files) == 1
        processed_excel_path = os.path.join(temp_dir, processed_files[0])

        wb_processed = openpyxl.load_workbook(processed_excel_path)
        ws_processed = wb_processed.active

        # 第 2 行 (GX-HT-2026-001-1) 应该标记为绿色
        row2_cell = ws_processed.cell(row=2, column=2)
        assert row2_cell.fill.start_color.rgb == '00C6EFCE' or row2_cell.fill.start_color.rgb == 'C6EFCE'

        # 第 3 行 (WH-HT-2026-002-2) 应该标记为绿色
        row3_cell = ws_processed.cell(row=3, column=2)
        assert row3_cell.fill.start_color.rgb == '00C6EFCE' or row3_cell.fill.start_color.rgb == 'C6EFCE'

        # 第 4 行 (ZH-HT-2026-003-1) 非管线部，不应标记为绿色
        row4_cell = ws_processed.cell(row=4, column=2)
        assert row4_cell.fill.fill_type is None or row4_cell.fill.start_color.rgb != '00C6EFCE'

        # 校验状态列内容
        status_col = ws_processed.max_column
        assert '已匹配' in str(ws_processed.cell(row=2, column=status_col).value)
        assert '非管线部' in str(ws_processed.cell(row=4, column=status_col).value)
        assert '未找到' in str(ws_processed.cell(row=5, column=status_col).value)

        # 5. 校验磁盘附件文件生成
        lease_file = os.path.join(temp_dir, '租赁类', 'GX-HT-2026-001', '光纤协议.pdf')
        service_file = os.path.join(temp_dir, '服务类', 'WH-HT-2026-002', '维护方案.docx')
        assert os.path.exists(lease_file)
        assert os.path.exists(service_file)

        # 6. 校验 ZIP 压缩包
        zip_files = [f for f in os.listdir(temp_dir) if f.endswith('.zip')]
        assert len(zip_files) == 1
        with zipfile.ZipFile(os.path.join(temp_dir, zip_files[0]), 'r') as zf:
            namelist = zf.namelist()
            assert any(f.endswith('.xlsx') for f in namelist)
            assert any('租赁类' in name and '光纤协议.pdf' in name for name in namelist)
            assert any('服务类' in name and '维护方案.docx' in name for name in namelist)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
