const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function element(properties = {}) {
  return Object.assign({ dataset: {}, events: {}, addEventListener(type, callback) { this.events[type] = callback; } }, properties);
}
function row(index, value = '') {
  const deleted = element({ name: `rows-${index}-DELETE`, checked: false });
  const amount = element({ name: `rows-${index}-amount`, value });
  const target = element({ name: `rows-${index}-receivable_line`, tagName: 'SELECT', value: '1',
    selectedOptions: [{ dataset: { balance: '50.00' } }] });
  const fields = [deleted, amount, target];
  const result = {
    classList: { toggle() {} },
    querySelector(selector) {
      if (selector.includes('DELETE')) return deleted;
      if (selector.includes('settlement-amount')) return amount;
      if (selector.includes('receivable_line')) return target;
      return null;
    },
    querySelectorAll() { return fields; },
    deleted, amount, target,
  };
  target.closest = () => result;
  return result;
}
const rows = [row(0, '12.34')];
const only = element({ checked: false });
const source = element({ value: '7', selectedOptions: [{ dataset: { balance: '30.00' } }] });
const nodes = {
  'settlement-form': element({
    querySelector() { return only; },
    querySelectorAll() { return rows; },
  }),
  'allocation-total': element(),
  'allocation-card': element(),
  'settlement-submit': element({ dataset: { normalLabel: '确认分配' } }),
  'source-search': element(),
  'load-source': element(),
  'id_settlement-source': source,
  'id_rows-TOTAL_FORMS': element({ value: '1' }),
  'rows-empty': element({ innerHTML: '<div id="rows-__prefix__">#__number__</div>' }),
  'rows-forms': element({ insertAdjacentHTML(position, html) {
    assert.equal(position, 'beforeend');
    assert(!html.includes('__prefix__') && !html.includes('__number__'));
    rows.push(row(rows.length));
  } }),
};
const add = element({ dataset: { addForm: 'rows' } });
const options = [element({ value: '7', selected: true, textContent: 'FLOW-1' }),
  element({ value: '8', selected: false, textContent: 'FLOW-2' })];
const location = { href: 'https://example.test/settle/?line=3', assign(url) { this.assigned = url; } };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../netbox_contract/static/netbox_contract/revenue_settlement.js'), 'utf8'), {
  document: {
    getElementById(id) { return nodes[id]; },
    querySelectorAll(selector) { return selector === '[data-add-form]' ? [add] : options; },
  }, location, URL,
});
const form = nodes['settlement-form'];
assert.equal(nodes['allocation-total'].textContent, '12.34');
rows[0].deleted.checked = true;
form.events.change({ target: rows[0].deleted });
assert.equal(nodes['allocation-total'].textContent, '0.00');
assert(rows[0].amount.disabled && !rows[0].deleted.disabled);
rows[0].deleted.checked = false;
only.checked = true;
form.events.input();
assert(nodes['allocation-card'].hidden && rows[0].target.disabled);
assert.equal(nodes['settlement-submit'].textContent, '仅保存记录，稍后关联');
only.checked = false;
form.events.input();
assert(!rows[0].target.disabled);
rows[0].amount.value = '';
form.events.change({ target: rows[0].target });
assert.equal(rows[0].amount.value, '30.00');
rows[0].amount.value = '10.00';
form.events.change({ target: rows[0].target });
assert.equal(rows[0].amount.value, '10.00'); // Never overwrite an operator's amount.
add.events.click();
assert.equal(nodes['id_rows-TOTAL_FORMS'].value, 2);
form.events.change({ target: rows[1].target });
assert.equal(rows[1].amount.value, ''); // Batch allocation stays explicit.
nodes['source-search'].events.input({ target: { value: 'FLOW-1' } });
assert(options[1].hidden && !options[0].hidden);
nodes['load-source'].events.click();
assert(location.assigned.includes('line=3') && location.assigned.includes('source=7'));
form.events.submit();
assert(nodes['settlement-submit'].disabled);
console.log('PASS: deleted/registration-only rows, cent totals, single/batch defaults, adding rows, search and submit guard');
