const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
function classes() {
  const values = new Set();
  return {toggle(n, on) { if (on) values.add(n); else values.delete(n); }, contains(n) { return values.has(n); }};
}
function camel(name) { return name.replace(/-([a-z])/g, (_, char) => char.toUpperCase()); }
function matches(node, selector) {
  return selector.split(',').some(raw => {
    const part = raw.trim();
    const name = part.match(/^\[name="([^"]+)"\]$/);
    if (name) return node.name === name[1];
    const data = part.match(/^\[data-([^\]]+)\]$/);
    return data ? Object.hasOwn(node.dataset, camel(data[1])) : false;
  });
}
function control(name, value = '', dataset = {}) {
  const label = {classList: classes(), textContent: name};
  const row = {classList: classes(), hidden: false, querySelector: () => label};
  const result = {name, value, dataset, row, options: [], attributes: {}, label,
    matches(selector) { return matches(this, selector); },
    closest(selector) { return selector === 'form' ? this.form : row; },
    setAttribute(name, value) { this.attributes[name] = value; }};
  result.tomselect = {enable() { this.disabled = false; }, disable() { this.disabled = true; }, refreshState() {},
    setValue(value) { result.value = value; }, control_input: {setAttribute() {}}};
  return result;
}
function form(fields) {
  const result = {querySelector(selector) { return fields.find(item => matches(item, selector)) || null; },
    querySelectorAll(selector) { return fields.filter(item => matches(item, selector)); }};
  for (const item of fields) item.form = result;
  return result;
}
const lineMode = control('pricing_mode', 'fixed', {pricingSelector:'line'});
const price = control('unit_price', '10', {pricingModes:'unit'});
const quantity = control('quantity', '2', {pricingModes:'unit'});
const unit = control('unit', '米', {pricingModes:'unit'});
const amount = control('agreed_amount', '1000', {pricingModes:'fixed'});
const lineForm = form([lineMode, price, quantity, unit, amount]);
const ruleType = control('rule_type','milestone',{billingRuleType:''});
const method = control('amount_method','fixed',{pricingSelector:'rule',billingRuleTypes:'milestone one_time',billingRuleRequired:'false'});
const fixed = control('fixed_amount','100',{pricingModes:'fixed recurring',billingRuleTypes:'milestone one_time',billingRuleRequired:'false'});
const percentage = control('milestone_percentage','20',{pricingModes:'percentage recurring',billingRuleTypes:'milestone one_time',billingRuleRequired:'false'});
const recDate = control('receivable_date','2026-02-10',{billingRuleTypes:'milestone one_time',billingRuleRequired:'true'});
const ruleForm = form([ruleType,method,fixed,percentage,recDate]);
const forms = [lineForm,ruleForm];
const listeners = {};
const context = {window:{},setTimeout:callback=>callback(),document:{
  querySelectorAll(selector) {
    if (selector === 'form') return forms;
    return forms.flatMap(item=>item.querySelectorAll(selector));
  },
  addEventListener(name, callback) { (listeners[name] ||= []).push(callback); }
}};
const billingScript=fs.readFileSync(path.join(__dirname,'../netbox_contract/static/netbox_contract/billing_rule_form.js'),'utf8');
const pricingScript=fs.readFileSync(path.join(__dirname,'../netbox_contract/static/netbox_contract/revenue_pricing_form.js'),'utf8');
vm.runInNewContext(billingScript,context);
vm.runInNewContext(pricingScript,context);
function change(input,value) {
  input.value=value;
  for (const callback of listeners.change) callback({target:input});
}
function visible(input,on,required=false) {
  assert.equal(input.row.hidden,!on,input.name);
  assert.equal(input.disabled,!on,input.name);
  assert.equal(input.required,on&&required,input.name);
  assert.equal(input.tomselect.disabled,!on,input.name);
  assert.equal(input.label.classList.contains('required'),on&&required,input.name);
}
visible(amount,true,true); visible(price,false);
change(lineMode,'unit'); visible(amount,false); visible(price,true,true); visible(quantity,true,true); visible(unit,true,true);
change(lineMode,'fixed'); assert.equal(price.value,'10','Unsaved hidden values are preserved but disabled');
visible(fixed,true,true); visible(percentage,false);
change(method,'percentage'); visible(fixed,false); visible(percentage,true,true); visible(recDate,true,true);
change(ruleType,'recurring'); visible(method,false); visible(fixed,false); visible(percentage,false); visible(recDate,false);
change(ruleType,'one_time'); visible(method,true,true); visible(percentage,true,true); visible(recDate,true,true);
change(method,'fixed'); visible(fixed,true,true); visible(percentage,false);
for (const callback of listeners['htmx:afterSettle']) callback();
visible(recDate,true,true);
const before=listeners.change.length;
vm.runInNewContext(pricingScript,context);
assert.equal(listeners.change.length,before,'HTMX must not register duplicate handlers');
console.log('PASS: pricing UI modes, required fields, TomSelect, billing-script interaction, date rules and HTMX');
