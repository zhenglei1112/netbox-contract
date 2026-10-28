"""Read-only audit of imported periods against the real generation service."""
import importlib.util
import json
import sys
from datetime import date
from decimal import Decimal

import replace_revenue_demo_data as s


def main():
    path = s.Path(__file__).resolve().parents[1] / 'netbox_contract/services/revenue_generation.py'
    spec = importlib.util.spec_from_file_location('demo_generation_audit', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    data = {m: s.all_rows(m) for m in s.MODELS}
    lines = {r['id']: {**r, 'valid_from': date.fromisoformat(r['valid_from']),
                       'valid_to': date.fromisoformat(r['valid_to']) if r['valid_to'] else None,
                       'unit_price': Decimal(str(r['unit_price'])), 'quantity': Decimal(str(r['quantity']))}
             for r in data['contract-lines']}
    rules = {}
    for source in data['billing-rules']:
        rule = {**source, 'contract_line_id': source['contract_line']}
        for name in ('valid_from', 'valid_to', 'receivable_date'):
            rule[name] = date.fromisoformat(rule[name]) if rule.get(name) else None
        for name in ('fixed_amount', 'milestone_percentage', 'unit_price', 'quantity'):
            rule[name] = Decimal(str(rule[name])) if rule.get(name) is not None else None
        rules[rule['id']] = rule
    keys = [r['idempotent_key'] for r in data['receivable-lines']]
    results = []
    errors = []
    for row in data['receivable-lines']:
        rule = rules[row['billing_rule']]
        line = lines[row['contract_line']]
        if not rule['is_active'] or line['status'] != 'active':
            results.append({'line': row['id'], 'status': 'historical_inactive'})
            continue
        period = row['start_date'][:7]
        preview = module.build_receivable_generation_preview([line], [rule], period, existing_idempotent_keys=keys)
        result = preview['rows'][0]
        if result['will_create'] or result['idempotent_key'] != row['idempotent_key']:
            errors.append({'line': row['id'], 'result': str(result)})
        # Without a duplicate key the service must calculate the imported gross amount.
        proposed = module.build_receivable_generation_preview([line], [rule], period)['rows'][0]
        if proposed['amount'] != Decimal(str(row['amount'])):
            errors.append({'line': row['id'], 'amount': str(proposed['amount']), 'stored': row['amount']})
        results.append({'line': row['id'], 'duplicate_prevented': not result['will_create'], 'amount': str(proposed['amount'])})
    report = {'checked_receivable_lines': len(results), 'results': results, 'errors': errors}
    s.save_json('generation-audit.json', report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if errors:
        raise RuntimeError('Generation compatibility audit failed')


if __name__ == '__main__':
    main()
