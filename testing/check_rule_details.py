"""Verify type-specific billing-rule details and render the production table."""

from datetime import date
from decimal import Decimal
from importlib.machinery import ModuleSpec
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as NS

from django.conf import settings
from django.template import Context, Engine, Library

ROOT = Path(__file__).resolve().parents[1]
package = ModuleType('netbox_contract')
package.__path__ = [str(ROOT / 'netbox_contract')]
package.__spec__ = ModuleSpec('netbox_contract', loader=None, is_package=True)
sys.modules['netbox_contract'] = package
settings.configure(USE_I18N=False)

from netbox_contract.services.revenue_rule_details import build_rule_detail_sections


def rule(rule_type='milestone', **kwargs):
    return NS(**dict(pk=1, rule_type=rule_type, status='effective', receivable_date=date(2026, 10, 2),
                     get_rule_type_display='阶段性', get_amount_method_display='固定金额',
                     get_billing_cycle_display='月度', get_billing_cycle_mode_display='自然月',
                     get_billing_direction_display='后付', get_proration_rule_display='按实际天数',
                     bill_generation_day=5, **kwargs))


line = NS(pricing_mode='fixed', agreed_amount=Decimal('1000000'))
fixed = rule(amount_method='fixed', fixed_amount=Decimal('200000'), milestone_percentage=Decimal('99'))
percentage = rule(amount_method='percentage', milestone_percentage=Decimal('30'), fixed_amount=Decimal('1'))
sections = build_rule_detail_sections(line, [fixed, percentage])
first, second = sections[0]['entries']
assert (first['payment_amount'], first['payment_percentage']) == (Decimal('200000'), Decimal('20'))
assert first['percentage_is_calculated'] and not first['amount_is_calculated']
assert (second['payment_amount'], second['payment_percentage']) == (Decimal('300000'), Decimal('30'))
assert second['amount_is_calculated'] and not second['percentage_is_calculated']
unit_line = NS(pricing_mode='unit', unit_price=Decimal('3.33'), quantity=Decimal('3'))
entry = build_rule_detail_sections(unit_line, [rule(amount_method='fixed', fixed_amount=Decimal('1'))])[0]['entries'][0]
assert entry['payment_percentage'] == Decimal('10.01')
zero_line = NS(pricing_mode='fixed', agreed_amount=Decimal('0'))
assert build_rule_detail_sections(zero_line, [fixed])[0]['entries'][0]['payment_percentage'] is None
assert build_rule_detail_sections(line, [rule(amount_method='fixed', fixed_amount=None)])[0]['entries'][0]['payment_amount'] is None
tiny = rule(amount_method='percentage', milestone_percentage=Decimal('0.05'))
assert build_rule_detail_sections(unit_line, [tiny])[0]['entries'][0]['payment_amount'] == Decimal('0.00')

source = (ROOT / 'netbox_contract/templates/netbox_contract/inc/revenue_rule_sections.html').read_text(encoding='utf-8')
library = Library()


@library.simple_tag(name='url')
def url_stub(*args, **kwargs):
    return '/rule/'


@library.simple_tag(name='render_table')
def render_table_stub(table):
    return ''


engine = Engine(dirs=[str(ROOT / 'netbox_contract/templates')])
from netbox_contract.templatetags.revenue_status import register as status_tags
engine.template_libraries['revenue_status'] = status_tags
engine.template_builtins.append(status_tags)
engine.template_builtins.append(library)
template = engine.from_string(source)


def render(rules, base=line):
    return template.render(Context({'group': {'rule_sections': build_rule_detail_sections(base, rules)}},
                                   use_l10n=False))


stage_html = render([fixed, percentage])
assert '200000.00' in stage_html and '20.00%' in stage_html
assert '300000.00' in stage_html and '30.00%' in stage_html
assert stage_html.count('自动计算') == 2
assert '付款额' in stage_html and '付款比例' in stage_html and '2026-10-02' in stage_html
for hidden in ('账单生成日', '结算方向', '折算规则', '按实际天数'):
    assert hidden not in stage_html, hidden
recurring = rule('recurring', amount_method='recurring')
recurring_html = render([recurring])
for visible in ('账单生成日', '结算方向', '折算规则', '按实际天数', '每月 5 日'):
    assert visible in recurring_html, visible
assert '付款比例' not in recurring_html
one_time = rule('one_time', amount_method='fixed', fixed_amount=Decimal('100000'))
mixed_html = render([fixed, recurring, one_time])
assert mixed_html.count('<table') == 3
assert '一次性付款' in mixed_html and '10.00%' in mixed_html
assert '无法计算' in render([fixed], zero_line)
assert '暂无计费规则' in render([])
order_source = (ROOT / 'netbox_contract/templates/netbox_contract/revenue_object.html').read_text(encoding='utf-8')
order_fragment = order_source[order_source.index('  {% for panel in revenue_related_panels %}'):order_source.index('{% plugin_right_page')]
order_template = engine.from_string(order_fragment)
order_path = '/plugins/contracts/revenue/orders/1/'
order_context = {'request': NS(path=order_path), 'revenue_related_panels': [
    {'title': '计费规则', 'kind': 'billing_rules', 'rule_groups': [
        {'contract_line': NS(pk=1, charge_item='Test item', contract_version_id=1),
         'rule_sections': build_rule_detail_sections(line, [fixed, recurring])},
    ]},
]}
order_html = order_template.render(Context(order_context, use_l10n=False))
assert '计费规则' in order_html and '200000.00' in order_html and '20.00%' in order_html
assert f'return_url={order_path}' in order_html and '%23contract-structure' not in order_html
assert '每月 5 日' in order_html and '编辑规则' in order_html and '删除规则' in order_html
order_context['revenue_related_panels'][0]['rule_groups'] = []
assert '暂无关联合同项' in order_template.render(Context(order_context, use_l10n=False))
contract_html = template.render(Context({'group': {'rule_sections': sections},
                                       'request': NS(path='/contract/1/'),
                                       'rule_return_anchor': 'contract-structure'}, use_l10n=False))
assert 'return_url=/contract/1/%23contract-structure' in contract_html
contract_source = (ROOT / 'netbox_contract/templates/netbox_contract/revenue_contract.html').read_text(encoding='utf-8')
order_start = contract_source.index('{% for ord in ws.orders %}')
order_end = contract_source.index('{% endfor %}', order_start) + len('{% endfor %}')
orders_template = engine.from_string(contract_source[order_start:order_end])
order_record = NS(pk=9, order_code='ORD-009', attachment='order.pdf')
orders_context = {'ws': {'orders': [order_record]}, 'request': NS(path='/contract/1/')}
orders_html = orders_template.render(Context(orders_context, use_l10n=False))
assert orders_html.index('data-pdf-url') < orders_html.index('title="编辑订单"')
assert 'data-pdf-title="订单/开工单 ORD-009 · PDF 附件"' in orders_html
assert 'data-bs-target="#revenue-version-pdf-modal"' in orders_html
order_record.attachment = ''
assert 'data-pdf-url' not in orders_template.render(Context(orders_context, use_l10n=False))
attachments_engine = Engine(dirs=[str(ROOT / 'netbox_contract/templates')], loaders=[
    ('django.template.loaders.locmem.Loader', {'generic/object.html': '{% block content %}{% endblock %}'}),
    'django.template.loaders.filesystem.Loader',
])
attachments_engine.template_libraries['revenue_status'] = status_tags
attachments_template = attachments_engine.get_template('netbox_contract/revenue_contract_attachments.html')
attachment_rows = [dict(source_type='合同版本', source='Version <1>', source_url='/version/1/',
                       name='Contract', filename='contract.pdf', can_preview=True, preview_url='/pdf/1/'),
                   dict(source_type='合同', source='Contract', source_url='/contract/1/',
                       name='Document', filename='notes.docx', can_preview=False, preview_url='/file/2/')]
attachments_html = attachments_template.render(Context({'attachments': attachment_rows}, use_l10n=False))
assert 'contract.pdf' in attachments_html and 'notes.docx' in attachments_html
assert 'Version &lt;1&gt;' in attachments_html
assert 'data-pdf-url="/pdf/1/"' in attachments_html and 'href="/file/2/"' in attachments_html
assert '暂无附件' in attachments_template.render(Context({'attachments': []}, use_l10n=False))
print('PASS: rule-specific columns, calculated payment amounts/percentages, mixed rules and missing/zero bases')
