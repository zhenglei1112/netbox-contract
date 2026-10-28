// Exercise the production script with NetBox-shaped fields and TomSelect controls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function classes() {
  const values = new Set();
  return {
    toggle(name, enabled) { if (enabled) values.add(name); else values.delete(name); },
    contains(name) { return values.has(name); },
  };
}

function field(types, required, enhanced = false) {
  const label = {classList: classes()};
  const row = {hidden: false, classList: classes(), querySelector: () => label};
  const attributes = {};
  const result = {
    value: 'preserved input', row, label, attributes,
    dataset: {billingRuleTypes: types, billingRuleRequired: String(required)},
    closest(selector) { assert.equal(selector, '.row.mb-3'); return row; },
    setAttribute(name, value) { attributes[name] = value; },
  };
  if (enhanced) result.tomselect = {
    disabled: false,
    enable() { this.disabled = false; },
    disable() { this.disabled = true; },
    refreshState() {},
    control_input: {setAttribute() {}},
  };
  return result;
}

const fields = [
  field('recurring', true, true), field('recurring', true), field('recurring', false),
  field('milestone one_time', true, true), field('milestone one_time', true),
  field('milestone one_time', false),
];
const form = {querySelectorAll: () => fields, querySelector: () => typeSelect};
const typeSelect = {value: '', closest: () => form, matches: () => true};
const listeners = {};
const document = {
  querySelectorAll: () => [typeSelect],
  addEventListener(name, callback) { (listeners[name] ||= []).push(callback); },
};
const context = {window: {}, document, setTimeout: callback => callback()};
const source = fs.readFileSync(path.join(__dirname, '../netbox_contract/static/netbox_contract/billing_rule_form.js'), 'utf8');
vm.runInNewContext(source, context);

function check(type) {
  for (const input of fields) {
    const visible = input.dataset.billingRuleTypes.split(' ').includes(type);
    const required = visible && input.dataset.billingRuleRequired === 'true';
    assert.equal(input.row.hidden, !visible);
    assert.equal(input.row.classList.contains('d-none'), !visible);
    assert.equal(input.disabled, !visible);
    assert.equal(input.required, required);
    assert.equal(input.label.classList.contains('required'), required);
    assert.equal(input.attributes['aria-required'], String(required));
    assert.equal(input.value, 'preserved input'); // Switching back preserves unsaved input.
    if (input.tomselect) {
      assert.equal(input.tomselect.disabled, !visible);
      assert.equal(input.tomselect.isRequired, required);
    }
  }
}

check('');
for (const type of ['recurring', 'milestone', 'one_time', 'recurring', '']) {
  typeSelect.value = type;
  listeners.change[0]({target: typeSelect});
  check(type);
}
// Loading an edit page or replacing an invalid form must use its current type.
typeSelect.value = 'milestone';
listeners['htmx:afterSettle'][0]();
check('milestone');
vm.runInNewContext(source, context);
check('milestone');
assert.equal(listeners.change.length, 1, 'Repeated HTMX loads must not duplicate listeners');
typeSelect.value = 'recurring';
listeners.reset[0]({target: form});
check('recurring');
console.log('Billing UI: types, visibility, required markers, TomSelect, preserved inputs, HTMX and reset passed.');
