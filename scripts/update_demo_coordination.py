"""为 192.168.30.178 的收入合同样例数据注入商务协同（已协调·可回款、客户争议等）样例。

支持两种运行模式：
1. 【NetBox Shell 模式（最推荐）】：在服务器上直接运行
   sudo /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py shell < scripts/update_demo_coordination.py

2. 【REST API 模式】：在本地传入 API Token 执行
   python scripts/update_demo_coordination.py --token "Token 0123456789abcdef..."
"""
import argparse
import json
import os
import sys
from datetime import date
from decimal import Decimal
from urllib.error import HTTPError
from urllib.request import Request, urlopen

# 强制无缓冲输出
print("\n>>> [1/3] update_demo_coordination 脚本已启动...", flush=True)

# 预设的商务协同样例配置
COORDINATION_SAMPLES = [
    # --- 1. 【已协调·可回款 (ready)】样例 ---
    {
        "bill_code": "DEMO-20260921-BILL-004-1-1",  # 合同004: 企业电路月中开通 (周期性)
        "coordination_status": "ready",
        "expected_pay_date": "2026-10-15",
        "coordination_notes": "销售已与客户财务对接确认，本月中旬安排网银付款",
    },
    {
        "bill_code": "DEMO-20260921-BILL-005-1-1",  # 合同005: 机房空间租赁调价 (调价变更)
        "coordination_status": "ready",
        "expected_pay_date": "2026-09-28",
        "coordination_notes": "客户已签认调价补充协议，剩余7500元款项已提交内审付款审批",
    },
    {
        "bill_code": "DEMO-20260921-BILL-007-1-1",  # 合同007: 园区工程三阶段交付 (阶段性首批)
        "coordination_status": "ready",
        "expected_pay_date": "2026-09-20",
        "coordination_notes": "阶段初验报告已盖章归档，尾款15000元客户已排期支付",
    },
    {
        "bill_code": "DEMO-20260921-BILL-011-1-1",  # 合同011: 城域网络年度框架 (框架订单一)
        "coordination_status": "ready",
        "expected_pay_date": "2026-09-25",
        "coordination_notes": "订单验收单与发票已签收，客户承诺9月底前结清账单",
    },

    # --- 2. 【客户争议/挂起 (disputed)】样例 ---
    {
        "bill_code": "DEMO-20260921-BILL-020-1-1",  # 合同020: 服务质量争议处理 (SLA扣款)
        "coordination_status": "disputed",
        "expected_pay_date": None,
        "coordination_notes": "客户提出SLA网络可用率故障扣款，待法务与商务协商减免方案",
    },
    {
        "bill_code": "DEMO-20260921-BILL-006-1-1",  # 合同006: 运维服务暂停 (暂停与风险)
        "coordination_status": "disputed",
        "expected_pay_date": None,
        "coordination_notes": "客户业务重组暂停服务，催收沟通中，暂缓付款",
    },
]


def run_django_orm():
    """在 Django / NetBox 进程内直接通过 ORM 更新数据"""
    from django.db import connection, transaction
    from netbox_contract import models as plugin_models

    print("=" * 60, flush=True)
    print(">>> [2/3] 正在通过 Django ORM 执行数据更新...", flush=True)
    print("=" * 60, flush=True)

    bill_model = plugin_models.RevenueReceivableBill

    # 检查数据库物理列是否存在
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
            [bill_model._meta.db_table]
        )
        existing_cols = {row[0] for row in cursor.fetchall()}

    if 'coordination_status' not in existing_cols:
        print("[-] 数据库表尚未包含 coordination_status 字段！", flush=True)
        print("[-] 请先在终端运行数据库迁移：", flush=True)
        print("    sudo /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py migrate netbox_contract", flush=True)
        return False

    updated_count = 0
    with transaction.atomic():
        for sample in COORDINATION_SAMPLES:
            bill_code = sample["bill_code"]
            qs = bill_model.objects.filter(bill_code=bill_code)
            if not qs.exists():
                print(f"[-] 未找到账单: {bill_code}", flush=True)
                continue

            bill = qs.first()
            old_status = getattr(bill, 'coordination_status', 'pending')
            bill.coordination_status = sample["coordination_status"]
            bill.expected_pay_date = (
                date.fromisoformat(sample["expected_pay_date"])
                if sample["expected_pay_date"] else None
            )
            bill.coordination_notes = sample["coordination_notes"]
            bill.save(update_fields=['coordination_status', 'expected_pay_date', 'coordination_notes'])
            updated_count += 1

            unreceived = bill.net_amount - bill.receipted_amount
            print(f"[+] 账单更新成功: {bill_code}", flush=True)
            print(f"    合同: {bill.contract.contract_code} | 未收金额: ¥{unreceived:,.2f}", flush=True)
            print(f"    状态: {old_status} -> {bill.get_coordination_status_display()}", flush=True)
            print(f"    预计回款日: {bill.expected_pay_date or '-'} | 备注: {bill.coordination_notes}", flush=True)

    print("=" * 60, flush=True)
    print(f">>> [3/3] 注入完成！共更新 {updated_count} 笔账单的商务协同状态。", flush=True)

    # 统计展示
    ready_bills = bill_model.objects.filter(coordination_status='ready', confirm_status='confirmed')
    total_ready_unrec = sum(
        (b.net_amount - b.receipted_amount for b in ready_bills if (b.net_amount - b.receipted_amount) > 0),
        Decimal('0')
    )
    print(f"当前【已协调·可回款】账单数: {ready_bills.count()} 笔，可回款净额: ¥{total_ready_unrec:,.2f}", flush=True)
    print("=" * 60, flush=True)
    return True


def run_rest_api(base_url, auth_token):
    """通过 NetBox REST API 远程更新数据"""
    print("=" * 60, flush=True)
    print(">>> [2/3] 正在通过 REST API 远程更新数据...", flush=True)
    print(f"目标服务器: {base_url}", flush=True)
    print("=" * 60, flush=True)

    headers = {
        'Authorization': auth_token if auth_token.startswith('Token ') else f'Token {auth_token}',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }

    api_url = base_url.rstrip('/') + '/api/plugins/contracts/revenue-receivable-bills/?limit=100'
    req = Request(api_url, headers=headers)
    try:
        with urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
    except HTTPError as e:
        print(f"API 请求失败: {e.code} {e.read().decode()}", flush=True)
        return False
    except Exception as e:
        print(f"连接失败: {e}", flush=True)
        return False

    bills_by_code = {b['bill_code']: b for b in data.get('results', [])}
    updated_count = 0

    for sample in COORDINATION_SAMPLES:
        code = sample['bill_code']
        if code not in bills_by_code:
            print(f"[-] 未在服务器上找到账单: {code}", flush=True)
            continue

        bill = bills_by_code[code]
        patch_url = f"{base_url.rstrip('/')}/api/plugins/contracts/revenue-receivable-bills/{bill['id']}/"
        payload = {
            'coordination_status': sample['coordination_status'],
            'expected_pay_date': sample['expected_pay_date'],
            'coordination_notes': sample['coordination_notes'],
        }

        patch_req = Request(
            patch_url,
            data=json.dumps(payload).encode('utf-8'),
            headers=headers,
            method='PATCH'
        )
        try:
            with urlopen(patch_req, timeout=30) as patch_resp:
                result = json.loads(patch_resp.read().decode())
                updated_count += 1
                unreceived = Decimal(str(result.get('net_amount', 0))) - Decimal(str(result.get('receipted_amount', 0)))
                print(f"[+] 账单更新成功: {code} (ID: {bill['id']})", flush=True)
                print(f"    状态: {result.get('coordination_status')}", flush=True)
                print(f"    未收金额: ¥{unreceived:,.2f} | 预计回款日: {result.get('expected_pay_date') or '-'}", flush=True)
        except HTTPError as e:
            print(f"[-] 更新 {code} 失败: {e.code} {e.read().decode()}", flush=True)

    print("=" * 60, flush=True)
    print(f">>> [3/3] REST API 更新完成！共更新 {updated_count} 笔账单。", flush=True)
    print("=" * 60, flush=True)
    return True


def execute():
    # 优先检测 Django ORM 环境
    try:
        from netbox_contract import models as _test_models  # noqa: F401
        is_django = True
    except Exception:
        is_django = False

    if is_django:
        run_django_orm()
        return

    # 若非 Django 环境，尝试命令行参数
    parser = argparse.ArgumentParser(description="更新收入合同样例数据中的商务协同字段")
    parser.add_argument("--url", default="http://192.168.30.178", help="NetBox 服务器地址")
    parser.add_argument("--token", default=os.environ.get("NETBOX_DEMO_AUTH", ""), help="API Token")
    args, _ = parser.parse_known_args()

    if args.token:
        run_rest_api(args.url, args.token)
    else:
        print("[-] 未处于 Django 运行时环境，且未提供 API Token。", flush=True)


# 顶层无条件执行，确保被重定向输入调用时立即生效
execute()
