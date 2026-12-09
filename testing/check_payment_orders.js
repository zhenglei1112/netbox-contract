const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

let handler;
let requested;
let replaced = false;
const notices = [];
const notificationErrors = [];
const toastBody = {};
let appendedToast;
let toastShown = false;
let toastHidden;
let toastDisposed = false;
let toastRemoved = false;
const nativeToast = {
  querySelector: selector => selector === '.toast-body' ? toastBody : null,
  addEventListener(name, callback) {
    assert.equal(name, 'hidden.bs.toast');
    toastHidden = callback;
  },
  remove() { toastRemoved = true; },
};
let sizedActions = 0;
let reloads = 0;
let historyPath;
let normalizeMutations;
const clearButtons = [];
const section = {
  dataset: {},
  querySelectorAll: () => [{classList: {add(size) {
    assert.equal(size, 'btn-sm');
    sizedActions++;
  }}}],
  contains: button => button?.inside === true,
  setAttribute() {}, removeAttribute() {},
  replaceChildren(...nodes) { replaced = nodes[0] === 'new table'; },
};
const context = {
  console: {error(...args) { notificationErrors.push(args); }},
  document: {
    body: {},
    querySelectorAll: () => clearButtons,
    addEventListener(name, callback) { handler = callback; },
    getElementById(id) {
      if (id === 'contract-order-error-toast') {
        return {content: {firstElementChild: {cloneNode: () => nativeToast}}};
      }
      if (id === 'django-messages') return {append(toast) { appendedToast = toast; }};
      return id === 'oa-contract-orders' ? section : null;
    },
  },
  window: {
    location: {href: 'https://netbox/contracts/1/?payment=5#faults', pathname: '/contracts/1/', reload() { reloads++; }},
    history: {state: {existing: true}, replaceState(state, title, path) { historyPath = path; }},
    oaNotify(message, level) { notices.push({message, level}); },
    Toast: class {
      constructor(toast) { assert.equal(toast, appendedToast); }
      show() { toastShown = true; }
      dispose() { toastDisposed = true; }
    },
  },
  MutationObserver: class {
    constructor(callback) { normalizeMutations = callback; }
    observe() {}
  },
  fetch: async url => { requested = url; return {ok: true, text: async () => '<section />'}; },
  DOMParser: class {
    parseFromString() { return {getElementById: () => ({childNodes: ['new table']})}; }
  },
  URL, AbortController,
};
vm.runInNewContext(fs.readFileSync('netbox_contract/static/netbox_contract/payment_orders.js', 'utf8'), context);
assert.equal(sizedActions, 1, 'Initial OA actions use the same small size as payment actions');

async function click(button, link = null) {
  let stopped = false;
  await handler({
    target: {closest: selector => selector === '[data-payment-orders-url]' ? button :
      selector === '#oa-contract-orders a[href^="?"]' ? link : null},
    preventDefault() { stopped = true; }, stopPropagation() { stopped = true; },
  });
  return stopped;
}

(async () => {
  assert.equal(await click({dataset: {paymentOrdersUrl: '/contracts/1/payment-orders/?payment=5'}}), false,
    'Native payment clicks must continue to the existing fault filter');
  assert.equal(requested, '/contracts/1/payment-orders/?payment=5');
  assert.ok(replaced, 'Replace the contents while retaining the OA section and its listeners');
  assert.equal(sizedActions, 2, 'Filtered OA actions retain the same button size');
  assert.equal(section.dataset.ordersEndpoint, '/contracts/1/payment-orders/');
  assert.equal(await click({inside: true, dataset: {paymentOrdersUrl: '/contracts/1/payment-orders/'}}), true);
  assert.equal(requested, '/contracts/1/payment-orders/');
  await click(null, {hasAttribute: () => false, getAttribute: () => '?payment=5&oa_orders-sort=number'});
  assert.equal(requested, '/contracts/1/payment-orders/?payment=5&oa_orders-sort=number');
  context.fetch = async () => ({ok: false, status: 500});
  await click({dataset: {paymentOrdersUrl: '/contracts/1/payment-orders/?payment=5'}});
  assert.deepEqual(notices.pop(), {message: '工单筛选失败，请稍后重试。', level: 'danger'});
  context.fetch = async () => ({ok: false, status: 403});
  await click({dataset: {paymentOrdersUrl: '/contracts/1/payment-orders/?payment=5'}});
  assert.deepEqual(notices.pop(), {message: '没有权限筛选这笔付款的工单。', level: 'danger'});

  const payment = {dataset: {paymentOrdersUrl: '/contracts/1/payment-orders/?payment=5'}};
  const failure = {message: '工单筛选失败，请稍后重试。', level: 'danger'};
  context.fetch = async () => { throw new TypeError('Network failure'); };
  await click(payment);
  assert.deepEqual(notices.pop(), failure);
  context.fetch = async () => ({ok: true, text: async () => '<html />'});
  const orderParser = context.DOMParser;
  context.DOMParser = class {
    parseFromString() { return {getElementById: () => null}; }
  };
  await click(payment);
  assert.deepEqual(notices.pop(), failure);
  context.DOMParser = orderParser;

  context.fetch = (url, {signal}) => new Promise((resolve, reject) => {
    signal.addEventListener('abort', () => reject(signal.reason), {once: true});
  });
  const canceled = click(payment);
  context.fetch = async () => ({ok: true, text: async () => '<section />'});
  await click(payment);
  await canceled;
  assert.deepEqual(notices, [], 'Canceling an obsolete request does not report an error');

  delete context.window.oaNotify;
  context.fetch = async () => ({ok: false, status: 500});
  await click(payment);
  assert.equal(appendedToast, nativeToast);
  assert.equal(toastBody.textContent, failure.message);
  assert.ok(toastShown, 'The native NetBox toast appears without the OA notifier');
  toastHidden();
  assert.ok(toastDisposed && toastRemoved, 'Dismissed fallback toasts are cleaned up');

  context.window.bootstrap = {Toast: context.window.Toast};
  delete context.window.Toast;
  toastShown = false;
  await click(payment);
  assert.ok(toastShown, 'The Bootstrap namespace can provide the native Toast constructor');

  const getElementById = context.document.getElementById;
  for (const missingId of ['contract-order-error-toast', 'django-messages']) {
    context.document.getElementById = id => id === missingId ? null : getElementById(id);
    await click(payment);
  }
  context.document.getElementById = getElementById;
  const findToastBody = nativeToast.querySelector;
  nativeToast.querySelector = () => null;
  await click(payment);
  nativeToast.querySelector = findToastBody;
  delete context.window.bootstrap;
  await click(payment);
  assert.deepEqual(notificationErrors.splice(0), Array.from({length: 4}, () => [failure.message]),
    'A missing template, container, body, or constructor logs the failure once');

  const toastError = new Error('Toast initialization failed');
  context.window.Toast = class { constructor() { throw toastError; } };
  toastRemoved = false;
  context.fetch = async () => ({ok: false, status: 403});
  await click(payment);
  assert.deepEqual(notificationErrors.splice(0), [['没有权限筛选这笔付款的工单。', toastError]]);
  assert.ok(toastRemoved, 'A partially attached toast is removed when initialization fails');
  const clearAttrs = {};
  const clear = {
    classList: {add(size) { assert.equal(size, 'btn-sm'); }},
    setAttribute(name, value) { clearAttrs[name] = value; },
  };
  clearButtons.push(clear);
  normalizeMutations([{addedNodes: [clear]}]);
  assert.equal(clearAttrs.title, '清除筛选');
  assert.equal(clearAttrs['aria-label'], '清除筛选');
  assert.equal(clearAttrs['data-contract-clear-filters'], '');
  for (const origin of ['orders', 'payments', 'faults']) {
    let prevented = false;
    let stopped = false;
    await handler({
      target: {closest: selector => selector.includes('[data-contract-clear-filters]') ? {origin} : null},
      preventDefault() { prevented = true; },
      stopImmediatePropagation() { stopped = true; },
    });
    assert.ok(prevented && stopped, `${origin}: prevent the plugin's partial clear handler`);
    assert.equal(historyPath, '/contracts/1/', `${origin}: remove all query filters and fragment`);
  }
  assert.equal(reloads, 3, 'Every clear performs a clean page load to reset all three plugin states');
  console.log('Payment order UI checks passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
