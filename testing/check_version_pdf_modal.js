const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname,
  '../netbox_contract/templates/netbox_contract/inc/revenue_version_pdf_modal.html'), 'utf8');
const script = source.match(/<script>([\s\S]*?)<\/script>/)[1];
assert.match(source, /<div class="modal" id="revenue-version-pdf-modal"/);
assert.match(source, /width: 94%/);
assert.match(source, /max-width: 1800px/);
const handlers = {};
const frame = {src: '', removeAttribute(name) { assert.equal(name, 'src'); this.src = ''; }};
const title = {textContent: ''};
const modal = {
  querySelector(selector) { return selector === 'iframe' ? frame : title; },
  addEventListener(event, callback) { handlers[event] = callback; },
};
vm.runInNewContext(script, {document: {getElementById(id) {
  assert.equal(id, 'revenue-version-pdf-modal');
  return modal;
}}});
for (const version of ['1', '2 <补充协议>']) {
  const url = `/plugins/contracts/revenue/contract-versions/${version[0]}/attachment/`;
  handlers['show.bs.modal']({relatedTarget: {dataset: {pdfUrl: url, versionCode: version}}});
  assert.equal(frame.src, '');
  handlers['shown.bs.modal']();
  assert.equal(frame.src, url);
  assert.equal(title.textContent, `合同版本 ${version} · PDF 附件`);
  handlers['hidden.bs.modal']();
  assert.equal(frame.src, '');
}
let prevented = false;
handlers['show.bs.modal']({relatedTarget: {dataset: {
  pdfUrl: '/plugins/contracts/revenue/orders/9/attachment/',
  pdfTitle: '订单/开工单 ORD-009 · PDF 附件',
}}});
assert.equal(frame.src, '');
handlers['shown.bs.modal']();
assert.equal(frame.src, '/plugins/contracts/revenue/orders/9/attachment/');
assert.equal(title.textContent, '订单/开工单 ORD-009 · PDF 附件');
assert.equal(frame.title, title.textContent);
handlers['hidden.bs.modal']();
assert.equal(frame.src, '');
handlers['show.bs.modal']({preventDefault() { prevented = true; }});
assert.equal(prevented, true);
handlers['shown.bs.modal']();
assert.equal(frame.src, '');
console.log('PASS: PDF modal loads the selected version, updates its title and clears on close');
