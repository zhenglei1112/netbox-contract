import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime

from django.apps import apps
from django.contrib.contenttypes.models import ContentType

try:
    from extras.scripts import BooleanVar, FileVar, Script, StringVar
except ImportError:
    # 兼容非 NetBox 宿主环境下的导入与测试
    class Script:
        pass

    class StringVar:
        def __init__(self, *args, **kwargs):
            pass

    class FileVar:
        def __init__(self, *args, **kwargs):
            pass

    class BooleanVar:
        def __init__(self, *args, **kwargs):
            pass


try:
    from netbox_contract.models import Contract
except ImportError:
    Contract = None

name = '管线部合同附件批量导出（Excel输入）'


def strip_contract_number_suffix(number_str):
    """去除合同编号末尾类似 -1, -2 等分期/补充后缀。

    针对末尾追加的 -1, -2 等单/双位后缀进行精确去除，同时保护正规三位及以上编号（如 -001, -2026）。
    """
    if not number_str:
        return ''
    cleaned = str(number_str).strip()
    # 匹配末尾类似 -1, -2, -9, —1, －2 等后缀
    return re.sub(r'[-—－][1-9]\d?$', '', cleaned).strip()


def sanitize_name(name_str):
    """过滤文件名或目录名中的非法字符，防止路径穿越和文件系统错误。"""
    if not name_str:
        return 'unnamed'
    sanitized = re.sub(r'[\\/*?:"<>|\r\n\t]+', '_', str(name_str)).strip()
    # 移除首尾的点、空格和下划线，避免产生隐藏文件或末尾下划线
    sanitized = sanitized.strip('._ ')
    return sanitized or 'unnamed'


def is_pipeline_department(contract):
    """判断合同的内部参与方是否为管线部。"""
    internal_party = getattr(contract, 'internal_party', '') or ''
    display_name = ''
    if hasattr(contract, 'get_internal_party_display'):
        try:
            display_name = contract.get_internal_party_display() or ''
        except Exception:
            display_name = ''

    check_values = [str(internal_party).strip(), str(display_name).strip()]
    for val in check_values:
        if val == '管线部' or '管线' in val:
            return True
    return False


def get_contract_procurement_category(contract):
    """从合同自定义字段获取采购品目，并判定所属分组：

    - 采购品目包含'租赁' -> 归入 '租赁类'
    - 其他（线路维护、应急抢修等） -> 归入 '服务类'
    返回: (category_group, item_display)
    """
    custom_fields = getattr(contract, 'custom_field_data', {}) or {}
    possible_keys = [
        'ProcurementItems',
        'procurement_items',
        'procurementitems',
        '采购品目',
        'procurement_item',
    ]

    raw_value = None
    for key in possible_keys:
        if key in custom_fields:
            raw_value = custom_fields[key]
            break

    if raw_value is None:
        for k, v in custom_fields.items():
            if 'procurement' in k.lower() or '采购' in k:
                raw_value = v
                break

    if raw_value is None:
        item_display = '未设置'
        return '服务类', item_display

    if isinstance(raw_value, (list, tuple, set)):
        item_display = '、'.join(str(x) for x in raw_value if x)
    else:
        item_display = str(raw_value).strip()

    if not item_display:
        item_display = '未设置'

    if '租赁' in item_display:
        return '租赁类', item_display
    else:
        return '服务类', item_display


def get_contract_attachments(contract):
    """从 netbox-attachments 插件中获取关联到指定合同的所有附件对象列表。

    严格兼容 object_type / content_type 两种字段名，以及新旧版本模型结构。
    """
    attachments = []
    contract_ct = ContentType.objects.get_for_model(contract)

    # 1. 尝试使用新版结构：NetBoxAttachmentAssignment
    try:
        assignment_model = apps.get_model('netbox_attachments', 'NetBoxAttachmentAssignment')
        field_names = {f.name for f in assignment_model._meta.get_fields()}
        kwargs = {'object_id': contract.pk}
        if 'object_type' in field_names:
            kwargs['object_type'] = contract_ct
        elif 'content_type' in field_names:
            kwargs['content_type'] = contract_ct

        assignments = (
            assignment_model.objects.filter(**kwargs)
            .select_related('attachment')
            .order_by('id')
        )
        for assignment in assignments:
            att = getattr(assignment, 'attachment', None)
            if att and getattr(att, 'file', None):
                attachments.append(att)
        if attachments:
            return attachments
    except Exception:
        pass

    # 2. 尝试使用经典结构：NetBoxAttachment 直接关联
    try:
        attachment_model = apps.get_model('netbox_attachments', 'NetBoxAttachment')
        field_names = {f.name for f in attachment_model._meta.get_fields()}
        kwargs = {'object_id': contract.pk}
        if 'object_type' in field_names:
            kwargs['object_type'] = contract_ct
        elif 'content_type' in field_names:
            kwargs['content_type'] = contract_ct

        qs = attachment_model.objects.filter(**kwargs).order_by('id')
        for att in qs:
            if getattr(att, 'file', None):
                attachments.append(att)
        if attachments:
            return attachments
    except Exception:
        pass

    # 3. 尝试 NetBox 内置 extras.Attachment（兜底兼容）
    try:
        extras_attachment = apps.get_model('extras', 'Attachment')
        field_names = {f.name for f in extras_attachment._meta.get_fields()}
        kwargs = {'object_id': contract.pk}
        if 'object_type' in field_names:
            kwargs['object_type'] = contract_ct
        elif 'content_type' in field_names:
            kwargs['content_type'] = contract_ct

        qs = extras_attachment.objects.filter(**kwargs).order_by('id')
        for att in qs:
            if getattr(att, 'file', None):
                attachments.append(att)
        if attachments:
            return attachments
    except Exception:
        pass

    return attachments


def get_default_export_path():
    """获取默认导出路径。

    优先使用 NetBox 的持久化媒体目录（MEDIA_ROOT/exports/pipeline_contracts），
    不仅绝对不会被 systemd PrivateTmp 隔离，而且可直接在服务器常规目录查看与 Web 下载。
    """
    try:
        from django.conf import settings
        if getattr(settings, 'MEDIA_ROOT', None):
            return os.path.join(settings.MEDIA_ROOT, 'exports', 'pipeline_contracts')
    except Exception:
        pass

    # 常见 NetBox 裸机部署路径
    standard_paths = [
        '/opt/netbox/netbox/media/exports/pipeline_contracts',
        '/opt/netbox/exports/pipeline_contracts',
    ]
    for standard_path in standard_paths:
        parent = os.path.dirname(os.path.dirname(standard_path))
        if os.path.exists(parent):
            return standard_path

    if os.name == 'posix':
        return '/opt/netbox/netbox/media/exports/pipeline_contracts'
    return os.path.join(tempfile.gettempdir(), 'pipeline_contracts')


def format_file_size(size_in_bytes):
    """格式化文件大小为易读的字符串。"""
    if size_in_bytes is None:
        return '0 B'
    try:
        size = float(size_in_bytes)
    except (ValueError, TypeError):
        return '0 B'

    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size < 1024.0 or unit == 'TB':
            return f'{size:.2f} {unit}' if unit != 'B' else f'{int(size)} B'
        size /= 1024.0
    return f'{size_in_bytes} B'


def find_contract_column_index(sheet, specified_col_name=None):
    """在工作表中定位合同编号所在列索引（1-based）。"""
    # 1. 如果用户明确指定了列名
    if specified_col_name:
        clean_spec = specified_col_name.strip().lower()
        for col in range(1, sheet.max_column + 1):
            val = str(sheet.cell(row=1, column=col).value or '').strip().lower()
            if clean_spec == val:
                return col

    # 2. 自动检测常见的合同编号列名
    target_names = ['合同编号', '合同号', '编号', 'contract_number', 'contractnumber', 'contract_no']
    for col in range(1, sheet.max_column + 1):
        val = str(sheet.cell(row=1, column=col).value or '').strip().lower()
        for t in target_names:
            if t in val:
                return col

    # 默认返回第一列
    return 1


class DownloadPipelineContractAttachments(Script):
    class Meta:
        name = '外购合同附件批量下载（Excel表格匹配）'
        description = (
            '上传 Excel 表格，根据合同编号列自动匹配内部参与方为管线部的外购合同，'
            '去除末尾 -1/-2 等后缀后下载附件并分目录归档，同时将表格中匹配成功的行标记为绿色。'
        )
        commit_default = False

    excel_file = FileVar(
        label='合同Excel表格',
        description='请上传包含合同编号列的 Excel 文件（支持 .xlsx 格式）',
        required=True,
    )

    contract_col_name = StringVar(
        label='合同编号列名',
        description='指定 Excel 表格中合同编号所在的列名称。留空则自动检测包含“合同编号”的列',
        default='合同编号',
        required=False,
    )

    export_path = StringVar(
        label='导出目标目录',
        description=(
            '服务器上保存附件及标记后 Excel 的绝对路径（系统会自动创建）。'
            '留空则默认保存在 NetBox 媒体目录（/opt/netbox/netbox/media/exports/pipeline_contracts）。'
        ),
        default='',
        required=False,
    )

    create_zip = BooleanVar(
        label='打包为ZIP压缩包',
        description='是否将导出的所有合同目录、附件以及处理后的 Excel 表格打包为一个ZIP文件',
        default=True,
        required=False,
    )

    def run(self, data, commit):
        import openpyxl
        from openpyxl.styles import PatternFill

        excel_upload = data.get('excel_file')
        specified_col_name = (data.get('contract_col_name') or '').strip()
        user_export_path = (data.get('export_path') or '').strip()
        target_root = user_export_path if user_export_path else get_default_export_path()
        do_zip = data.get('create_zip', True)

        if not excel_upload:
            self.log_failure('未上传 Excel 文件，请选择要处理的表格。')
            return '### 执行结果：未上传 Excel 文件。'

        # 确保导出根目录存在并具备写权限
        try:
            os.makedirs(target_root, exist_ok=True)
            probe_file = os.path.join(target_root, f'.perm_probe_{datetime.now().timestamp()}.tmp')
            with open(probe_file, 'w', encoding='utf-8') as f:
                f.write('write_permission_check')
            if os.path.exists(probe_file):
                os.remove(probe_file)
        except PermissionError as pe:
            import getpass

            curr_user = getpass.getuser()
            self.log_failure(
                f'目标目录 [{target_root}] 权限不足 (Permission Denied)！'
                f'当前后台运行用户为 [{curr_user}]。'
            )
            error_lines = [
                f'### ❌ 权限错误：当前 NetBox 进程用户 `{curr_user}` 无法写入目录 `{target_root}`',
                '',
                f'> **错误详情**：`{pe}`',
                '',
                '**解决方法（请在服务器终端执行）：**',
                (
                    f'1. 为目录分配权限：\n'
                    f'   ```bash\n'
                    f'   sudo chown -R {curr_user}:{curr_user} {target_root}\n'
                    f'   # 或开放写权限\n'
                    f'   sudo chmod -R 775 {target_root}\n'
                    f'   ```'
                ),
                '2. 或者将“导出目标目录”留空（默认使用媒体目录）。',
            ]
            return '\n'.join(error_lines)
        except Exception as e:
            self.log_failure(f'创建导出根目录失败 [{target_root}]: {e}')
            return f'### 错误：无法创建导出目录 `{target_root}`: {e}'

        # 加载 Excel 文件
        try:
            wb = openpyxl.load_workbook(excel_upload)
            sheet = wb.active
        except Exception as e:
            self.log_failure(f'读取 Excel 文件失败: {e}')
            return f'### 错误：无法打开上传的 Excel 文件: {e}'

        contract_col = find_contract_column_index(sheet, specified_col_name)
        header_val = sheet.cell(row=1, column=contract_col).value
        self.log_info(
            f'成功加载 Excel 表格，定位合同编号列为第 {contract_col} 列（表头名: {header_val}），'
            f'总行数: {sheet.max_row}'
        )

        # 准备新增/扩展的状态列
        status_col = sheet.max_column + 1
        sheet.cell(row=1, column=status_col, value='【NetBox附件处理状态】')

        # 绿色填充样式（浅绿色，清晰美观）
        green_fill = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')

        matched_contracts_info = []
        skipped_contracts_info = []
        total_attachment_count = 0
        total_attachment_bytes = 0
        success_row_count = 0
        processed_contracts_cache = {}

        # 遍历 Excel 数据行（从第 2 行开始）
        for row_idx in range(2, sheet.max_row + 1):
            cell = sheet.cell(row=row_idx, column=contract_col)
            raw_value = cell.value
            if raw_value is None:
                continue

            raw_str = str(raw_value).strip()
            if not raw_str:
                continue

            # 去除末尾 -1, -2 等后缀
            clean_number = strip_contract_number_suffix(raw_str) or raw_str

            # 检查合同信息缓存，避免同一合同多次重复查询
            if clean_number in processed_contracts_cache:
                contract_result = processed_contracts_cache[clean_number]
            else:
                contracts = Contract.objects.filter(number=clean_number)
                if not contracts.exists():
                    contracts = Contract.objects.filter(number__iexact=clean_number)

                if not contracts.exists():
                    contract_result = {'status': 'not_found', 'number': clean_number}
                else:
                    contract = contracts.first()
                    party_name = getattr(contract, 'internal_party', '')
                    if hasattr(contract, 'get_internal_party_display'):
                        try:
                            party_name = contract.get_internal_party_display() or party_name
                        except Exception:
                            pass

                    if not is_pipeline_department(contract):
                        contract_result = {
                            'status': 'not_pipeline',
                            'contract': contract,
                            'number': clean_number,
                            'name': contract.name,
                            'internal_party': party_name,
                        }
                    else:
                        category_group, item_display = get_contract_procurement_category(contract)
                        attachments = get_contract_attachments(contract)
                        clean_dir_name = sanitize_name(contract.number or f'contract_{contract.pk}')
                        clean_group_name = sanitize_name(category_group)
                        contract_subdir = os.path.join(target_root, clean_group_name, clean_dir_name)
                        os.makedirs(contract_subdir, exist_ok=True)

                        saved_files = []
                        for idx, att in enumerate(attachments, start=1):
                            try:
                                original_filename = ''
                                if hasattr(att, 'filename') and att.filename:
                                    original_filename = att.filename
                                elif hasattr(att.file, 'name') and att.file.name:
                                    original_filename = os.path.basename(att.file.name)

                                display_name = getattr(att, 'name', '') or original_filename or f'attachment_{att.pk}'
                                clean_filename = sanitize_name(display_name)
                                orig_ext = os.path.splitext(original_filename)[1] if original_filename else ''
                                if orig_ext and not clean_filename.lower().endswith(orig_ext.lower()):
                                    clean_filename = f'{clean_filename}{orig_ext}'

                                target_file_path = os.path.join(contract_subdir, clean_filename)
                                dup_index = 1
                                file_stem, file_ext = os.path.splitext(clean_filename)
                                while os.path.exists(target_file_path):
                                    target_file_path = os.path.join(
                                        contract_subdir,
                                        f'{file_stem}_{dup_index}{file_ext}',
                                    )
                                    dup_index += 1

                                with att.file.open('rb') as src_f, open(target_file_path, 'wb') as dst_f:
                                    shutil.copyfileobj(src_f, dst_f)
                                    f_size = os.path.getsize(target_file_path)

                                total_attachment_count += 1
                                total_attachment_bytes += f_size
                                saved_files.append({
                                    'name': os.path.basename(target_file_path),
                                    'path': target_file_path,
                                    'size': f_size,
                                    'size_display': format_file_size(f_size),
                                })
                            except Exception as err:
                                self.log_failure(
                                    f'合同 [{clean_number}] 附件 (ID: {getattr(att, "pk", idx)}) 保存失败: {err}'
                                )

                        c_info = {
                            'status': 'success',
                            'contract': contract,
                            'number': clean_number,
                            'name': contract.name,
                            'internal_party': party_name,
                            'category_group': category_group,
                            'procurement_item': item_display,
                            'subdir': os.path.join(clean_group_name, clean_dir_name),
                            'subdir_path': contract_subdir,
                            'files': saved_files,
                        }
                        matched_contracts_info.append(c_info)
                        contract_result = c_info
                        self.log_success(
                            f'合同编号 [{clean_number}] 匹配成功：分组 [{category_group}]，'
                            f'保存附件 {len(saved_files)} 个 -> 子目录: {clean_group_name}/{clean_dir_name}'
                        )

                processed_contracts_cache[clean_number] = contract_result

            # 根据匹配结果更新 Excel 该行样式与状态列
            if contract_result['status'] == 'success':
                success_row_count += 1
                # 将整行有效单元格标记为绿色
                for col_idx in range(1, status_col + 1):
                    sheet.cell(row=row_idx, column=col_idx).fill = green_fill

                f_count = len(contract_result['files'])
                grp = contract_result['category_group']
                sheet.cell(
                    row=row_idx,
                    column=status_col,
                    value=f'已匹配 (管线部-{grp})，导出附件 {f_count} 个',
                )
            elif contract_result['status'] == 'not_pipeline':
                party = contract_result.get('internal_party', '未知')
                sheet.cell(
                    row=row_idx,
                    column=status_col,
                    value=f'跳过 (内部参与方非管线部: {party})',
                )
                skipped_contracts_info.append({
                    'row': row_idx,
                    'raw_number': raw_str,
                    'clean_number': clean_number,
                    'name': contract_result.get('name', '—'),
                    'internal_party': party,
                    'reason': f'内部参与方非管线部（{party}）',
                })
            else:
                sheet.cell(row=row_idx, column=status_col, value='未找到外购合同')
                skipped_contracts_info.append({
                    'row': row_idx,
                    'raw_number': raw_str,
                    'clean_number': clean_number,
                    'name': '—',
                    'internal_party': '—',
                    'reason': '系统未找到对应编号的外购合同',
                })

        # 保存标记处理后的 Excel 文件
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        processed_excel_name = f'processed_contracts_{timestamp}.xlsx'
        processed_excel_path = os.path.join(target_root, processed_excel_name)
        try:
            wb.save(processed_excel_path)
            self.log_success(f'已生成标记后的 Excel 文件：{processed_excel_path}')
        except Exception as e:
            self.log_failure(f'保存标记后的 Excel 文件失败: {e}')

        # 生成打包 ZIP 压缩文件
        zip_path = None
        if do_zip and (matched_contracts_info or os.path.exists(processed_excel_path)):
            try:
                zip_filename = f'pipeline_contracts_attachments_{timestamp}.zip'
                zip_path = os.path.join(target_root, zip_filename)

                with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zip_file:
                    # 放入处理后的 Excel
                    if os.path.exists(processed_excel_path):
                        zip_file.write(processed_excel_path, arcname=processed_excel_name)

                    # 放入各合同子目录及附件
                    for c_info in matched_contracts_info:
                        for f_info in c_info['files']:
                            arcname = os.path.join(c_info['subdir'], f_info['name'])
                            zip_file.write(f_info['path'], arcname=arcname)

                self.log_success(f'成功生成包含附件与 Excel 的 ZIP 归档包：{zip_path}')
            except Exception as e:
                self.log_warning(f'打包 ZIP 文件失败: {e}')
                zip_path = None

        # 按分组归类统计
        groups_data = {'租赁类': [], '服务类': []}
        for c in matched_contracts_info:
            grp = c['category_group']
            if grp not in groups_data:
                groups_data[grp] = []
            groups_data[grp].append(c)

        # 构建 Markdown 报告输出
        lines = []
        lines.append('# 外购合同附件批量导出报告（Excel匹配）')
        lines.append('')
        lines.append('## 一、总体汇总')
        lines.append(f'- **Excel数据总行数**：{sheet.max_row - 1} 行')
        lines.append(f'- **成功匹配并标记绿色行数**：{success_row_count} 行')
        lines.append(f'- **符合条件独立合同数**：{len(matched_contracts_info)} 份')
        lines.append(f'- **导出附件总数**：{total_attachment_count} 个')
        lines.append(f'- **导出附件总容量**：{format_file_size(total_attachment_bytes)}')
        lines.append(f'- **标记后Excel文件**：`{processed_excel_path}`')
        if zip_path:
            lines.append(f'- **ZIP 归档压缩包**：`{zip_path}` ({format_file_size(os.path.getsize(zip_path))})')
        lines.append(f'- **导出根目录**：`{target_root}`')
        lines.append('')

        lines.append('### 分组统计概览')
        lines.append('| 分组类别 | 合同份数 | 附件总数 | 附件总大小 |')
        lines.append('| :--- | :--- | :--- | :--- |')
        for grp_name in ['租赁类', '服务类']:
            grp_contracts = groups_data.get(grp_name, [])
            grp_file_count = sum(len(c['files']) for c in grp_contracts)
            grp_bytes = sum(sum(f['size'] for f in c['files']) for c in grp_contracts)
            lines.append(
                f'| **{grp_name}** | {len(grp_contracts)} | {grp_file_count} 个 | {format_file_size(grp_bytes)} |'
            )
        lines.append('')

        # 二、按分组与子目录分别输出各合同及附件清单
        lines.append('## 二、合同与附件清单（按分组及子目录）')
        if not matched_contracts_info:
            lines.append('> ⚠️ **未在 Excel 中匹配到符合条件（存在且内部参与方为管线部）的合同。**')
        else:
            for grp_name in ['租赁类', '服务类']:
                grp_contracts = groups_data.get(grp_name, [])
                if not grp_contracts:
                    continue

                lines.append(f'### 📂 分组：{grp_name}（共 {len(grp_contracts)} 份合同）')
                lines.append('')

                for idx, c in enumerate(grp_contracts, start=1):
                    file_count = len(c['files'])
                    lines.append(f'#### {idx}. 子目录：`{c["subdir"]}`')
                    lines.append(f'- **合同编号**：{c["number"]}')
                    lines.append(f'- **合同名称**：{c["name"]}')
                    lines.append(f'- **采购品目**：{c["procurement_item"]}')
                    lines.append(f'- **内部参与方**：{c["internal_party"]}')
                    lines.append(f'- **目录路径**：`{c["subdir_path"]}`')
                    lines.append(f'- **附件数量**：{file_count} 个')
                    lines.append('')

                    if c['files']:
                        lines.append('| 序号 | 附件文件名 | 大小 | 存放路径 |')
                        lines.append('| :--- | :--- | :--- | :--- |')
                        for f_idx, f in enumerate(c['files'], start=1):
                            lines.append(f'| {f_idx} | {f["name"]} | {f["size_display"]} | `{f["path"]}` |')
                    else:
                        lines.append('*该合同暂无附件。*')
                    lines.append('')

        # 三、跳过与未匹配记录
        if skipped_contracts_info:
            lines.append('## 三、跳过与未匹配行记录')
            lines.append('| Excel行号 | 原始编号 | 提取编号 | 合同名称 | 内部参与方 | 说明原因 |')
            lines.append('| :--- | :--- | :--- | :--- | :--- | :--- |')
            for s_idx, s in enumerate(skipped_contracts_info, start=1):
                name_str = s.get('name', '—')
                party_str = s.get('internal_party', '—')
                lines.append(
                    f'| 第 {s["row"]} 行 | {s["raw_number"]} | {s["clean_number"]} | '
                    f'{name_str} | {party_str} | {s["reason"]} |'
                )
            lines.append('')

        # 四、文件提取指引
        lines.append('## 四、文件提取指引')
        lines.append('> **💡 提示**：系统会自动递归创建目标目录，标记后的 Excel 表格已自动填充绿色并归档。')
        if zip_path:
            lines.append(f'- **归档 ZIP 路径**：`{zip_path}`')
            lines.append(f'- **标记后 Excel 路径**：`{processed_excel_path}`')
            lines.append(f'- **完整根目录**：`{target_root}`')
        lines.append('')

        return '\n'.join(lines)
