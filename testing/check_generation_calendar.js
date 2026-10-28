// Verify asynchronous selection behavior with intentionally reordered responses.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

(async () => {
  const callbacks = {};
  const attributes = {};
  const confirm = {disabled: false};
  const fields = {range_type: 'month', year: '2026', month: '4', quarter: '2', confirm_status: 'draft',
    csrfmiddlewaretoken: 'csrf', preview_token: 'signed-preview'};
  const form = {reportValidity: () => true};
  const root = {
    dataset: {url: '/generate/'}, innerHTML: '',
    querySelector: selector => selector === 'form' ? form : confirm,
    addEventListener: (name, callback) => { callbacks[name] = callback; },
    setAttribute: (name, value) => { attributes[name] = value; },
    getAttribute: name => attributes[name],
  };
  const classes = new Set(['d-none']);
  const error = {textContent: '', classList: {
    add: value => classes.add(value), remove: value => classes.delete(value),
  }};
  const requests = [];
  const urls = [];
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    '../netbox_contract/static/netbox_contract/generation_calendar.js'), 'utf8'), {
    document: {getElementById: id => id === 'generation-calendar-root' ? root : error},
    FormData: class { [Symbol.iterator]() { return Object.entries(fields)[Symbol.iterator](); } },
    URLSearchParams, AbortController,
    history: {replaceState: (state, title, url) => urls.push(url)},
    fetch: (url, options) => new Promise(resolve => requests.push({url, options, resolve})),
  });
  function choose(month) {
    callbacks.click({preventDefault() {}, target: {closest: selector =>
      selector === '[data-calendar-month]' ? {dataset: {calendarMonth: String(month)}} : null}});
  }
  const flush = () => new Promise(resolve => setImmediate(resolve));
  choose(4);
  choose(7);
  assert.equal(requests.length, 2);
  assert.equal(requests[0].options.signal.aborted, true);
  assert.equal(confirm.disabled, true);
  assert.equal(attributes['aria-busy'], 'true');
  assert.match(requests[1].url, /month=7/);
  assert.match(requests[1].url, /quarter=3/);
  assert.doesNotMatch(requests[1].url, /csrf|signed-preview/);
  requests[1].resolve({ok: true, json: async () => ({html: '<section>July preview</section>'})});
  await flush();
  assert.match(root.innerHTML, /July/);
  assert.equal(attributes['aria-busy'], 'false');
  requests[0].resolve({ok: true, json: async () => ({html: '<section>April preview</section>'})});
  await flush();
  assert.match(root.innerHTML, /July/);
  assert.match(urls.at(-1), /month=7/);

  choose(8);
  requests[2].resolve({ok: false, status: 403});
  await flush();
  assert.equal(classes.has('d-none'), false);
  assert.match(error.textContent, /权限/);
  assert.equal(confirm.disabled, true);
  assert.match(root.innerHTML, /July/);

  choose(9);
  requests[3].resolve({ok: true, json: async () => ({html: '<section>September preview</section>'})});
  await flush();
  assert.equal(classes.has('d-none'), true);
  assert.match(root.innerHTML, /September/);
  attributes['aria-busy'] = 'true';
  let prevented = false;
  callbacks.submit({submitter: {matches: () => true}, preventDefault: () => { prevented = true; }});
  assert.equal(prevented, true);
  console.log('Calendar UI: period selection, stale-response rejection, abort, error recovery and submit guard passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
