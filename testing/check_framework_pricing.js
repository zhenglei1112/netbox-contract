const assert = require('node:assert/strict');
const {parseSchedule} = require('../netbox_contract/static/netbox_contract/framework_pricing.js');
const sample = {
  schema_version: 1, kind: 'framework', currency: 'CNY',
  effective: {}, settlement: {}, materials: [],
  services: [{code:'A1',name:'纤芯改跳',unit:'fault',method:'fixed',tiers:[],unit_price:'2000.00'}],
};
assert.deepEqual(parseSchedule('{}'), {});
assert.deepEqual(parseSchedule(JSON.stringify(sample)), sample);
assert.equal(parseSchedule(JSON.stringify(sample)).services[0].unit_price, '2000.00');
for (const raw of ['null','[]','1','bad',JSON.stringify({...sample, schema_version:2}),
  JSON.stringify({...sample, kind:'daily'}), JSON.stringify({...sample, materials:null}),
  JSON.stringify({...sample, services:[...sample.services,...sample.services]}),
  JSON.stringify({...sample, services:[{...sample.services[0], tiers:[null]}]}),
  JSON.stringify({...sample, services:[{...sample.services[0], method:'recurring'}]})]) {
  assert.throws(() => parseSchedule(raw), undefined, raw);
}
const legacy = {...sample, services:[{...sample.services[0], status:'priced'}], materials:[{code:'M1', name:'光缆', unit:'km', unit_price:null, status:'missing'}]};
const normalized = parseSchedule(JSON.stringify(legacy));
assert.ok(!('status' in normalized.services[0]));
assert.ok(!('status' in normalized.materials[0]));
assert.equal(normalized.services[0].unit_price, '2000.00');
// HTML-like document data must remain text through parse/export, never evaluated.
const malicious = {...sample, notes:'<img src=x onerror="alert(1)">'};
assert.deepEqual(parseSchedule(JSON.stringify(parseSchedule(JSON.stringify(malicious)))), malicious);
console.log('Framework pricing parser/import/export checks passed');

// Run the actual event handlers with a tiny DOM fixture, including async local
// File.text(), overwrite cancellation, and the download Blob contents.
const fs = require('node:fs');
const vm = require('node:vm');
class Element {
  constructor(tagName = '') {
    this.tagName = tagName.toUpperCase(); this.attributes = {};
    this.children = []; this.handlers = {}; this.dataset = {}; this.style = {setProperty() {}};
    this.classList = {add() {}}; this.value = ''; this.textContent = ''; this.hidden = false;
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(event, callback) { (this.handlers[event] ||= []).push(callback); }
  click() { this.clicked = true; }
  scrollIntoView() {}
  focus() { this.focused = true; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  async fire(event, data = {}) { for (const callback of this.handlers[event] || []) await callback(data); }
}
const root = new Element();
root.dataset.profilesId = 'profiles'; root.dataset.templateId = 'template';
const type = new Element(); type.value = 'framework';
const form = new Element(); form.elements = {namedItem: () => type};
const textarea = new Element(); textarea.value = '{}'; textarea.name = 'maintenance_pricing'; textarea.form = form;
const controls = {'textarea':textarea};
for (const key of ['fields','error','message','apply','create','clear','import','export','toolbar',
  'dialog','open','close','done','summary','cancel','clear-prices','count']) {
  controls[`[data-pricing-${key}]`] = new Element();
}
root.querySelector = selector => controls[selector];
const profiles = {textContent:JSON.stringify({framework:'framework', daily:'disabled'})};
const template = {textContent:JSON.stringify(sample)};
let confirmResult = true;
let exportedBlob;
const browser = {
  document: {readyState:'complete', querySelectorAll: () => [root],
    createElement: tag => new Element(tag), getElementById: id => id === 'profiles' ? profiles : template,
    addEventListener() {}},
  window: {confirm: () => confirmResult}, Blob,
  URL: {createObjectURL(blob) { exportedBlob = blob; return 'blob:local-test'; }, revokeObjectURL() {}},
  setTimeout(callback) { callback(); },
};
vm.runInNewContext(fs.readFileSync(require.resolve('../netbox_contract/static/netbox_contract/framework_pricing.js'), 'utf8'), browser);
function upload(raw) {
  return controls['[data-pricing-import]'].fire('change', {target:{value:'fixture.json', files:[{size:raw.length,text:async () => raw}]}});
}
function descendants(node) { return [node, ...node.children.flatMap(descendants)]; }
function editorNodes() { return descendants(controls['[data-pricing-fields]']); }
function control(label, parent = controls['[data-pricing-fields]']) { return descendants(parent).find(node => node.attributes['aria-label'] === label); }
function tableRows(className) {
  const table = editorNodes().find(node => node.tagName === 'TABLE' && node.className.includes(className));
  assert.ok(table, `Editable table exists: ${className}`);
  return table.children.find(node => node.tagName === 'TBODY').children;
}
function clickButton(label, parent = controls['[data-pricing-fields]']) {
  const node = descendants(parent).find(node => node.tagName === 'BUTTON' && node.textContent === label);
  assert.ok(node, `Button exists: ${label}`);
  return node.fire('click', {stopPropagation() {}});
}
(async () => {
  assert.ok(!controls['[data-pricing-dialog]'].open, 'Editor starts closed');
  await controls['[data-pricing-open]'].fire('click');
  assert.equal(controls['[data-pricing-dialog]'].open, true, 'Open button shows page overlay');
  await upload(JSON.stringify(sample));
  assert.deepEqual(JSON.parse(textarea.value), sample, 'Import populates the submitted JSON field');
  assert.ok(controls['[data-pricing-summary]'].textContent.includes('服务 1 项'));
  await controls['[data-pricing-done]'].fire('click');
  assert.equal(controls['[data-pricing-dialog]'].open, false, 'Done closes without submitting the contract');
  await controls['[data-pricing-open]'].fire('click');
  await controls['[data-pricing-close]'].fire('click');
  assert.deepEqual(JSON.parse(textarea.value), sample, 'Closing retains the page draft');
  await controls['[data-pricing-open]'].fire('click');
  await controls['[data-pricing-dialog]'].fire('click', {target:controls['[data-pricing-dialog]']});
  assert.equal(controls['[data-pricing-dialog]'].open, false, 'Backdrop click closes the overlay');
  let enterPrevented = false;
  await controls['[data-pricing-dialog]'].fire('keydown', {
    key:'Enter', target:{tagName:'INPUT'}, preventDefault() { enterPrevented = true; },
  });
  assert.equal(enterPrevented, true, 'Enter in a pricing input cannot submit the parent contract');
  await controls['[data-pricing-export]'].fire('click');
  assert.deepEqual(JSON.parse(await exportedBlob.text()), sample, 'Export preserves all fields and decimal strings');
  confirmResult = false;
  await upload(JSON.stringify({...sample, notes:'cancelled replacement'}));
  assert.deepEqual(JSON.parse(textarea.value), sample, 'Cancelling replacement keeps existing prices');
  await upload('null');
  assert.equal(controls['[data-pricing-error]'].hidden, false);
  assert.deepEqual(JSON.parse(textarea.value), sample, 'Invalid import keeps existing prices');
  type.value = 'daily'; await type.fire('change');
  assert.equal(controls['[data-pricing-fields]'].hidden, true);
  assert.equal(controls['[data-pricing-open]'].disabled, true);
  let prevented = false;
  await form.fire('submit', {preventDefault() { prevented = true; }});
  assert.equal(prevented, true, 'Daily contracts cannot submit framework prices');
  assert.deepEqual(JSON.parse(textarea.value), sample, 'Category changes do not discard prices');
  type.value = 'framework'; await type.fire('change');
  textarea.value = JSON.stringify({...sample, notes:'edited raw'});
  await textarea.fire('input');
  assert.equal(controls['[data-pricing-fields]'].inert, true, 'Raw edits cannot be overwritten by stale visual inputs');
  await controls['[data-pricing-apply]'].fire('click');
  assert.equal(controls['[data-pricing-fields]'].inert, false);
  assert.equal(JSON.parse(textarea.value).notes, 'edited raw');
  confirmResult = true;
  const editable = {...sample, services:[sample.services[0], {
    ...sample.services[0], code:'A3', name:'临时代通或在用光缆修复', method:'tiered', unit_price:null,
    tiers:[{label:'48芯及以下', unit_price:'4000'}],
  }], materials:[{code:'M1',name:'光缆',specification:'48芯',unit:'km',unit_price:'5200'}]};
  await upload(JSON.stringify(editable));
  function serviceRow(index) { return editorNodes().find(node => node.attributes['data-service-index'] === String(index)); }
  assert.equal(tableRows('framework-pricing-overview').length, 3, 'All services and extra materials share one overview');
  assert.equal(control('材料规格型号'), undefined, 'Materials remain collapsed initially');
  assert.equal(control('价格状态'), undefined);
  assert.ok(!editorNodes().some(node => node.tagName === 'TH' && node.textContent === '状态'));
  let price = control('每计量单位单价', serviceRow(0)); price.value = '1600'; await price.fire('input');
  assert.equal(JSON.parse(textarea.value).services[0].unit_price, '1600');
  await clickButton('展开档位', serviceRow(1));
  assert.equal(tableRows('framework-pricing-tiers').length, 1);
  const tierPrice = control('该档整次单价'); tierPrice.value = '4100'; await tierPrice.fire('input');
  await clickButton('增加档位');
  assert.equal(tableRows('framework-pricing-tiers').length, 2);
  await tableRows('framework-pricing-tiers')[1].children.at(-1).children[0].fire('click');
  assert.equal(tableRows('framework-pricing-tiers').length, 1);
  await clickButton('维护额外材料');
  assert.equal(tableRows('framework-pricing-materials').length, 1);
  assert.equal(control('材料规格型号').value, '48芯');
  const materialRow = tableRows('framework-pricing-materials')[0];
  const materialPrice = control('每计量单位单价', materialRow); materialPrice.value = '5300'; await materialPrice.fire('input');
  await clickButton('收起材料'); await clickButton('维护额外材料');
  assert.equal(control('每计量单位单价', tableRows('framework-pricing-materials')[0]).value, '5300');
  await clickButton('增加材料项目');
  assert.equal(tableRows('framework-pricing-materials').length, 2);
  await tableRows('framework-pricing-materials')[1].children.at(-1).children[1].fire('click');
  assert.equal(JSON.parse(textarea.value).materials.length, 1);
  await clickButton('增加服务项目');
  // New service settings appear in the inline subrow, immediately after the service.
  assert.ok(control('项目编码'));
  control('项目编码').value = 'X1'; await control('项目编码').fire('input');
  price = control('每计量单位单价', serviceRow(2)); price.value = '0'; await price.fire('input');
  assert.equal(JSON.parse(textarea.value).services[2].unit_price, '0', 'Explicit zero is retained without status');
  await control('删除服务项目', serviceRow(2)).fire('click');
  assert.equal(JSON.parse(textarea.value).services.length, 2);
  assert.equal(JSON.parse(textarea.value).services[1].tiers[0].unit_price, '4100');
  await controls['[data-pricing-clear-prices]'].fire('click');
  let updated = JSON.parse(textarea.value);
  assert.equal(updated.services.length, 2); assert.equal(updated.materials.length, 1);
  assert.equal(updated.services[1].tiers[0].unit_price, null);
  assert.equal(updated.materials[0].unit_price, null);
  assert.ok(!('status' in updated.services[0]));
  // Cancel restores the complete draft present when the modal was opened.
  await controls['[data-pricing-close]'].fire('click');
  await controls['[data-pricing-open]'].fire('click');
  const beforeCancel = textarea.value;
  price = control('每计量单位单价', serviceRow(0)); price.value = '999'; await price.fire('input');
  await controls['[data-pricing-cancel]'].fire('click');
  assert.equal(textarea.value, beforeCancel);
  await upload(JSON.stringify({...sample, services:[]}));
  await clickButton('维护额外材料'); await clickButton('增加材料项目');
  assert.equal(JSON.parse(textarea.value).materials.length, 1);
  await upload(JSON.stringify({...sample, services:[{
    ...sample.services[0], method:'duration', unit_price:null,
    base_hours:'8', base_price:'3000', overtime_price:'375', overtime_rounding:'pending',
  }]}));
  await clickButton('配置', serviceRow(0));
  assert.equal(control('首班次费用').value, '3000');
  const overtime = control('超时每小时费用'); overtime.value = '400'; await overtime.fire('input');
  assert.equal(JSON.parse(textarea.value).services[0].overtime_price, '400');
  await upload(JSON.stringify({...sample, services:[{...sample.services[0],status:'not_agreed',unit_price:null}]}));
  await controls['[data-pricing-clear-prices]'].fire('click');
  assert.ok(!('status' in JSON.parse(textarea.value).services[0]), 'Legacy status is removed on import and save');
  const readRoot = new Element(); readRoot.dataset = {readonly:'true', valueId:'value'};
  const readFields = new Element();
  readRoot.querySelector = selector => selector === '[data-pricing-fields]' ? readFields : undefined;
  const readBrowser = {...browser, document:{...browser.document, querySelectorAll:()=>[readRoot],
    getElementById:()=>({textContent:JSON.stringify(editable)})}};
  vm.runInNewContext(fs.readFileSync(require.resolve('../netbox_contract/static/netbox_contract/framework_pricing.js'), 'utf8'), readBrowser);
  assert.ok(descendants(readFields).some(node => node.textContent === '¥ 2,000.00'), 'Readonly service table formats actual prices');
  const materialTab = descendants(readFields).find(node => node.tagName === 'BUTTON' && node.children[0]?.textContent === '额外材料');
  await materialTab.fire('click');
  assert.ok(descendants(readFields).some(node => node.textContent === '48芯'), 'Readonly material tab shows actual specifications');
  assert.ok(!descendants(readFields).some(node => node.tagName === 'TH' && node.textContent === '状态'));
  assert.ok(!descendants(readFields).some(node => node.tagName === 'INPUT'), 'Readonly tabs never render editable inputs');
  console.log('Overview editing, tier expansion, extra materials, clear prices and cancel checks passed');
  console.log('Framework pricing file import, export Blob, cancellation, category and raw edit checks passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
