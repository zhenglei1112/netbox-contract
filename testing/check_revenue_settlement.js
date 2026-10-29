const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function element(properties = {}) {
  return Object.assign({ dataset: {}, events: {}, removeAttribute(name) { delete this[name]; },
    addEventListener(type, callback) { this.events[type] = callback; } }, properties);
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
  'source-summary': element(),
  'source-load-error': element(),
  'source-available': element(),
  'source-record-link': element(),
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
const fetches = [];
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../netbox_contract/static/netbox_contract/revenue_settlement.js'), 'utf8'), {
  document: {
    getElementById(id) { return nodes[id]; },
    querySelectorAll(selector) { return selector === '[data-add-form]' ? [add] : options; },
  }, location, URL, fetch(url) { return new Promise(resolve => fetches.push({ url, resolve })); },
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
form.events.submit();
assert(nodes['settlement-submit'].disabled);
(async () => {
  form.dataset = { kind: 'receipt', mode: 'existing' };
  const first = form.events.change({ target: source });
  assert(nodes['settlement-submit'].disabled);
  assert(fetches[0].url.searchParams.get('line') === '3');
  assert(fetches[0].url.searchParams.get('format') === 'source');
  source.value = '8';
  const second = form.events.change({ target: source });
  fetches[1].resolve({ ok: true, json: async () => ({ label: 'FLOW-2', url: '/flow/8', available: '90.00' }) });
  await second;
  fetches[0].resolve({ ok: true, json: async () => ({ label: 'FLOW-1', url: '/flow/7', available: '10.00' }) });
  await first;
  assert.equal(nodes['source-record-link'].textContent, 'FLOW-2');
  assert.equal(nodes['source-available'].textContent, '90.00');
  assert(!nodes['settlement-submit'].disabled);
  const failed = form.events.change({ target: source });
  fetches[2].resolve({ ok: false });
  await failed;
  assert(!nodes['source-load-error'].hidden && nodes['settlement-submit'].disabled);
  source.value = '';
  await form.events.change({ target: source });
  assert(nodes['source-summary'].hidden && !nodes['settlement-submit'].disabled);
  // Renaming new invoice details preserves the chosen detail; deleting it must
  // require an explicit new choice instead of silently moving the allocation.
  const invoiceRows = [row(0)];
  const detailRows = [row(0), row(1)];
  detailRows.forEach((detail, index) => {
    const original = detail.querySelector;
    detail.itemName = { name: `details-${index}-item_name`, value: `明细${index + 1}` };
    detail.querySelector = selector => selector.includes('item_name') ? detail.itemName : original(selector);
  });
  const detailSelect = { value: '1', replaceChildren(...options) { this.options = options; this.value = options[0]?.value; } };
  const invoiceForm = element({ dataset: { kind: 'invoice', mode: 'new' },
    querySelector() { return null; },
    querySelectorAll(selector) {
      if (selector.includes('new_line_no')) return [detailSelect];
      return selector.startsWith('#rows-forms') ? invoiceRows : [...invoiceRows, ...detailRows];
    },
  });
  const invoiceNodes = { ...nodes, 'settlement-form': invoiceForm, 'id_settlement-source': null,
    'rows-empty': { content: { querySelectorAll() { return []; } } }, 'source-search': null, 'source-detail-body': null };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../netbox_contract/static/netbox_contract/revenue_settlement.js'), 'utf8'), {
    document: { getElementById(id) { return invoiceNodes[id]; },
      querySelectorAll(selector) { return selector.startsWith('#details-forms') ? detailRows : []; } },
    Option: function(text, value) { this.text = text; this.value = value; },
  });
  detailRows[0].itemName.value = '更新后的收费内容';
  invoiceForm.events.input();
  assert.equal(detailSelect.value, '1');
  assert(detailSelect.options[1].text.includes('更新后的收费内容'));
  detailRows[0].deleted.checked = true;
  invoiceForm.events.input();
  assert.equal(detailSelect.value, '');
  console.log('PASS: compact form controls, automatic source loading, stale-response isolation and failed-load guard');
})().catch(error => { console.error(error); process.exitCode = 1; });
