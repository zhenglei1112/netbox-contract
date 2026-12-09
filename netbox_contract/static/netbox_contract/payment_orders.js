(() => {
  const clearSelector = '[data-contract-clear-filters], [data-oa-payment-clear], ' +
    '#contract_otn_faults button[title="清除故障筛选"]';
  function normalizeClearButtons() {
    document.querySelectorAll(clearSelector).forEach(button => {
      button.classList.add('btn-sm');
      button.setAttribute('title', '清除筛选');
      button.setAttribute('aria-label', '清除筛选');
      button.setAttribute('data-contract-clear-filters', '');
    });
  }
  normalizeClearButtons();
  // Other plugins replace the payment header and fault card asynchronously.
  document.addEventListener('htmx:afterSwap', normalizeClearButtons);
  const filterObserver = new MutationObserver(records => {
    if (records.some(record => record.addedNodes.length)) normalizeClearButtons();
  });
  filterObserver.observe(document.body, {childList: true, subtree: true});
  function sizeOrderActions(section) {
    section?.querySelectorAll('.btn[data-oa-payment-filter], .btn[data-oa-contract-open]')
      .forEach(button => button.classList.add('btn-sm'));
  }
  function notifyOrderFilterError(message) {
    let toast;
    try {
      if (typeof window.oaNotify === 'function') {
        window.oaNotify(message, 'danger');
        return;
      }
      const Toast = window.Toast || window.bootstrap?.Toast;
      const template = document.getElementById('contract-order-error-toast');
      const container = document.getElementById('django-messages');
      toast = template?.content?.firstElementChild?.cloneNode(true);
      const body = toast?.querySelector('.toast-body');
      if (typeof Toast !== 'function' || !container || !body) {
        console.error(message);
        return;
      }
      body.textContent = message;
      container.append(toast);
      const notification = new Toast(toast);
      toast.addEventListener('hidden.bs.toast', () => {
        notification.dispose();
        toast.remove();
      }, {once: true});
      notification.show();
    } catch (error) {
      toast?.remove();
      console.error(message, error);
    }
  }
  sizeOrderActions(document.getElementById('oa-contract-orders'));
  let pending;
  document.addEventListener('click', async event => {
    const clear = event.target.closest(clearSelector);
    if (clear) {
      event.preventDefault();
      event.stopImmediatePropagation();
      pending?.abort();
      // All three plugins own filter state and in-flight requests. A clean page
      // load resets their closures as well as URL filters, never restoring an
      // already-filtered DOM snapshot from another plugin's clear handler.
      window.history.replaceState(window.history.state, '', window.location.pathname);
      window.location.reload();
      return;
    }
    const section = document.getElementById('oa-contract-orders');
    const button = event.target.closest('[data-payment-orders-url]');
    const tableLink = event.target.closest('#oa-contract-orders a[href^="?"]');
    const sortLink = section?.dataset.ordersEndpoint && tableLink &&
      !tableLink.hasAttribute('data-oa-payment-filter');
    if (!section || (!button && !sortLink)) return;
    const url = button ? button.dataset.paymentOrdersUrl :
      section.dataset.ordersEndpoint + tableLink.getAttribute('href');
    // Native payment buttons also issue their existing HTMX fault request.
    if (sortLink || section.contains(button)) {
      event.preventDefault();
      event.stopPropagation();
    }
    pending?.abort();
    const controller = new AbortController();
    pending = controller;
    section.setAttribute('aria-busy', 'true');
    let failureMessage = '工单筛选失败，请稍后重试。';
    try {
      const response = await fetch(url, {signal: controller.signal});
      if (controller.signal.aborted) return;
      if (!response.ok) {
        if (response.status === 403) failureMessage = '没有权限筛选这笔付款的工单。';
        throw new Error('Order filter request failed');
      }
      const html = await response.text();
      if (controller.signal.aborted) return;
      const result = new DOMParser().parseFromString(html, 'text/html')
        .getElementById('oa-contract-orders');
      if (!result) throw new Error('Invalid order filter result');
      // Preserve the original section: OA attaches its payment actions to it.
      section.replaceChildren(...result.childNodes);
      sizeOrderActions(section);
      section.dataset.ordersEndpoint = new URL(url, window.location.href).pathname;
      window.htmx?.process(section);
    } catch {
      if (!controller.signal.aborted) notifyOrderFilterError(failureMessage);
    } finally {
      if (pending === controller) section.removeAttribute('aria-busy');
    }
  }, true);
})();
