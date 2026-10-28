// Exercise locale application, HTMX, mobile widgets and reinitialization.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const events = {};
let creations = 0;
function input(value = '') {
  return {value, matches: selector => selector === 'input[data-revenue-date-picker]'};
}
function picker(field, mobile = false) {
  const control = () => ({attrs: {}, setAttribute(name, value) { this.attrs[name] = value; }});
  return {
    isMobile: mobile, updates: [],
    currentYearElement: control(), monthsDropdownContainer: control(),
    set(options) { this.updates.push(options); },
    setDate(value, trigger, format) { this.reset = {value, trigger, format}; },
    destroy() { this.destroyed = true; delete field._flatpickr; },
  };
}
const existing = input('2026-10-27');
existing._flatpickr = picker(existing);
const fresh = input();
const mobile = input('2026-01-15');
mobile._flatpickr = picker(mobile, true);
const originalMobile = mobile._flatpickr;
const fields = [existing, fresh, mobile];
const context = {
  window: {flatpickr(field, options) {
    creations++;
    const instance = picker(field);
    instance.set(options);
    field._flatpickr = instance;
    return instance;
  }},
  document: {
    readyState: 'loading', querySelectorAll: () => fields,
    addEventListener(name, fn) { (events[name] ||= []).push(fn); },
  },
  setTimeout: fn => fn(), WeakSet,
};
const source = fs.readFileSync(path.join(__dirname,
  '../netbox_contract/static/netbox_contract/revenue_date_picker.js'), 'utf8');
vm.runInNewContext(source, context);
events.DOMContentLoaded[0]();
assert.equal(creations, 2);
assert.equal(originalMobile.destroyed, true);
for (const field of fields) {
  const config = field._flatpickr.updates[0];
  assert.equal(config.locale.months.longhand[9], '十月');
  assert.equal(config.locale.weekdays.longhand[2], '星期二');
  assert.equal(config.locale.firstDayOfWeek, 1);
  assert.equal(config.locale.yearAriaLabel, '年');
  assert.equal(config.dateFormat, 'Y-m-d');
  assert.equal(config.allowInput, true);
  assert.equal(config.disableMobile, true);
  assert.equal(field._flatpickr.currentYearElement.attrs['aria-label'], '年');
  assert.equal(field._flatpickr.currentYearElement.attrs.title, '滚动切换');
  assert.equal(field._flatpickr.monthsDropdownContainer.attrs['aria-label'], '月');
}
assert.equal(existing.value, '2026-10-27');
events['htmx:afterSettle'][0]();
assert.equal(existing._flatpickr.updates.length, 1);
fields.push(input('2026-12-31'));
events['htmx:afterSwap'][0]();
assert.equal(creations, 3);
existing._flatpickr = picker(existing);
events.focusin[0]({target: existing});
assert.equal(existing._flatpickr.updates.length, 1);
events.reset[0]({target: {querySelectorAll: () => fields}});
assert.equal(existing._flatpickr.reset.value, '2026-10-27');
assert.equal(fresh._flatpickr.reset.value, '');
vm.runInNewContext(source, context);
assert.equal(events['htmx:afterSwap'].length, 1);
console.log('Chinese calendar: locale, ISO values, initial/HTMX forms, mobile, reset and idempotency passed.');
