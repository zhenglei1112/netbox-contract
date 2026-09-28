from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace as NS

from netbox_contract.services.revenue_fiscal import build_fiscal_summary


def event(formed, amount, payments=(), adjustments=(), **overrides):
    row = {
        'is_confirmed': True, 'receivable_date': formed,
        'due_date': formed, 'net_amount': D(amount),
        'line': NS(status='active'), 'bill': NS(contract_id=1),
        'receipt_allocations': [NS(status=status, allocated_amount=D(amount),
                                   receipt=NS(receipt_date=day))
                                for day, amount, status in payments],
        'adjustment_records': [NS(status=status, amount=D(amount), adjustment_date=day)
                               for day, amount, status in adjustments],
    }
    return dict(row, **overrides)


def test_cross_year_collections_and_settled_receivables_reconcile():
    rows = [
        event(date(2025, 6, 1), '1000', [
            (date(2025, 12, 31), '200', 'active'),
            (date(2026, 1, 1), '300', 'active'),
            (date(2026, 10, 1), '100', 'active'),
            (date(2026, 2, 1), '900', 'canceled'),
        ]),
        event(date(2026, 2, 1), '400', [(date(2026, 3, 1), '400', 'active')]),
        event(date(2026, 10, 1), '2000'),
        event(date(2026, 1, 1), '500', is_confirmed=False),
        event(date(2026, 1, 1), '500', line=NS(status='canceled')),
    ]
    result = build_fiscal_summary(rows, today=date(2026, 9, 24))
    assert result['totals'] == {
        'opening': D('800'), 'additions': D('400'), 'adjustments': D('0'),
        'receipts': D('700'), 'closing': D('500'), 'overdue': D('500'),
    }
    assert result['selected'] == '2026'
    assert result['contract_count'] == 1


def test_historical_year_uses_receipt_dates_and_year_end_cutoff():
    row = event(date(2025, 1, 1), '1000', [
        (date(2025, 12, 31), '200', 'active'),
        (date(2026, 1, 1), '800', 'active'),
    ])
    result = build_fiscal_summary([row], fiscal_year='2025', today=date(2026, 9, 24))
    assert result['cutoff'] == date(2025, 12, 31)
    assert result['totals']['receipts'] == D('200')
    assert result['totals']['closing'] == D('800')


def test_dated_adjustments_do_not_change_prior_year_balance():
    row = event(date(2025, 1, 1), '650', adjustments=[
        (date(2025, 12, 31), '-100', 'confirmed'),
        (date(2026, 1, 1), '-200', 'confirmed'),
        (date(2026, 10, 1), '-50', 'confirmed'),
        (date(2026, 2, 1), '-500', 'draft'),
        (date(2026, 2, 1), '-500', 'canceled'),
    ])
    current = build_fiscal_summary([row], today=date(2026, 9, 24))['totals']
    assert current['opening'] == D('900')
    assert current['adjustments'] == D('-200')
    assert current['closing'] == D('700')
    prior = build_fiscal_summary([row], fiscal_year='2025', today=date(2026, 9, 24))['totals']
    assert prior['additions'] == D('1000')
    assert prior['adjustments'] == D('-100')
    assert prior['closing'] == D('900')


def test_all_periods_invalid_year_and_empty_data():
    row = event(date(2025, 1, 1), '100', [(date(2026, 1, 1), '100', 'active')])
    result = build_fiscal_summary([row], fiscal_year='all', today=date(2026, 9, 24))
    assert result['totals']['opening'] == 0
    assert result['totals']['additions'] == result['totals']['receipts'] == D('100')
    assert result['totals']['closing'] == 0
    for invalid in ['bad', '9999', '0', '2027']:
        assert build_fiscal_summary([], fiscal_year=invalid, today=date(2026, 9, 24))['selected'] == '2026'


def test_due_on_cutoff_is_not_overdue_and_undated_rows_are_excluded():
    result = build_fiscal_summary([
        event(date(2026, 1, 1), '100', due_date=date(2026, 9, 24)),
        event(None, '900'),
    ], today=date(2026, 9, 24))
    assert result['totals']['closing'] == D('100')
    assert result['totals']['overdue'] == 0


def test_empty_intermediate_year_keeps_prior_debt():
    result = build_fiscal_summary([event(date(2024, 1, 1), '100')],
                                  fiscal_year='2025', today=date(2026, 9, 24))
    assert result['selected'] == '2025'
    assert result['totals']['opening'] == result['totals']['closing'] == D('100')
    assert result['totals']['additions'] == 0


def test_overdue_actual_and_unbilled_plans_are_separate():
    from netbox_contract.services.revenue_portfolio import build_revenue_portfolio

    row = event(date(2025, 1, 1), '100')
    row.update(unreceived_amount=D('100'), receipted_amount=D('0'))
    batch = NS(schedule_state='firm', amount=D('200'), due_date=date(2026, 1, 1),
               rule=None, contract_line=None)
    result = build_revenue_portfolio([row], forecast_batches=[batch], today=date(2026, 9, 24))
    assert result['totals']['overdue_receivable'] == D('100')
    assert result['totals']['overdue_planned'] == D('200')
    assert result['totals']['overdue'] == D('300')


def test_monthly_flows_use_business_dates_and_reconcile_to_year():
    rows = [
        event(date(2025, 12, 1), '900', [(date(2026, 2, 1), '300', 'active')],
              [(date(2026, 3, 1), '-100', 'confirmed')]),
        event(date(2026, 1, 15), '500', [(date(2026, 4, 1), '500', 'active')]),
    ]
    result = build_fiscal_summary(rows, today=date(2026, 9, 24))
    months = result['months']
    assert len(months) == 12
    assert months[0]['key'] == '2026-01'
    assert months[0]['opening'] == D('1000')
    assert months[0]['additions'] == D('500')
    assert months[1]['receipts'] == D('300')
    assert months[2]['adjustments'] == D('-100')
    assert months[3]['receipts'] == D('500')
    for field in ('additions', 'adjustments', 'receipts'):
        assert sum(month[field] for month in months) == result['totals'][field]
    assert months[8]['closing'] == result['totals']['closing'] == D('600')
    assert months[9]['future']
    assert len(result['closing_details']) == 1
    assert result['closing_details'][0]['receivable_date'].year == 2025


def test_historical_months_exclude_subsequent_receipts():
    result = build_fiscal_summary([
        event(date(2025, 12, 1), '100', [(date(2026, 2, 1), '100', 'active')]),
    ], fiscal_year='2025', today=date(2026, 9, 24))
    assert result['months'][-1]['additions'] == D('100')
    assert sum(month['receipts'] for month in result['months']) == 0
    assert result['closing_details'][0]['closing'] == D('100')


def test_all_periods_months_cover_history_and_export_is_not_truncated():
    rows = [event(date(2025, 12, 1), '100') for _ in range(205)]
    result = build_fiscal_summary(rows, fiscal_year='all', today=date(2026, 9, 24))
    assert len(result['months']) == 24
    month = result['months'][11]
    assert len(month['details']) == len(result['closing_details']) == 200
    assert len(month['export_details']) == len(result['closing_export_details']) == 205


def _view_helpers():
    import ast
    import csv
    from pathlib import Path
    from django.conf import settings
    from django.http import HttpResponse

    if not settings.configured:
        settings.configure(DEFAULT_CHARSET='utf-8', USE_I18N=False)
    path = Path(__file__).resolve().parents[1] / 'views.py'
    names = {'_prepare_revenue_overview_navigation', '_export_revenue_fiscal_csv', '_revenue_csv_value'}
    tree = ast.parse(path.read_text(encoding='utf-8'))
    module = ast.Module(body=[node for node in tree.body if isinstance(node, ast.FunctionDef)
                             and node.name in names], type_ignores=[])
    namespace = {'HttpResponse': HttpResponse, 'csv': csv}
    exec(compile(module, str(path), 'exec'), namespace)
    return namespace


def test_navigation_and_csv_preserve_fiscal_context_and_full_records():
    import csv
    import io
    from django.http import QueryDict

    helpers = _view_helpers()
    fiscal = build_fiscal_summary([event(date(2025, 12, 1), '100') for _ in range(205)],
                                 fiscal_year='2025', today=date(2026, 9, 24))
    context = {'revenue_fiscal': fiscal}
    helpers['_prepare_revenue_overview_navigation'](
        context, QueryDict('customer=7&mode=fiscal&fiscal_year=2025&month=2025-12&export=fiscal_month'), 'fiscal')
    assert fiscal['selected_month']['key'] == '2025-12'
    current_query = QueryDict(context['current_query'])
    assert current_query['mode'] == 'current'
    assert current_query['customer'] == '7'
    assert 'month' not in current_query and 'export' not in current_query
    export_query = QueryDict(fiscal['selected_month']['export_query_string'])
    assert export_query['fiscal_year'] == '2025'
    assert export_query['export'] == 'fiscal_month'
    for scope in ('fiscal_month', 'fiscal_balances'):
        response = helpers['_export_revenue_fiscal_csv'](fiscal, scope)
        rows = list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))
        assert len(rows) == 206
        assert rows[1][:2] == ['2025', '2025-12-31']
        assert '2025' in response['Content-Disposition']
    helpers['_prepare_revenue_overview_navigation'](
        context, QueryDict('month=2026-02'), 'fiscal')
    assert fiscal['selected_month'] is None
    assert helpers['_export_revenue_fiscal_csv'](fiscal, 'fiscal_month') is None
