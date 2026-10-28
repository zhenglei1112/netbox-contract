(() => {
  const root = document.getElementById('generation-calendar-root');
  if (!root) return;
  const error = document.getElementById('generation-request-error');
  let sequence = 0;
  let controller;

  async function refresh(changes = {}) {
    const form = root.querySelector('form');
    if (!form.reportValidity()) return;
    const params = new URLSearchParams(new FormData(form));
    ['csrfmiddlewaretoken', 'preview_token', 'confirm'].forEach(key => params.delete(key));
    for (const [key, value] of Object.entries(changes)) params.set(key, String(value));
    params.set('format', 'calendar');
    const current = ++sequence;
    if (controller) controller.abort();
    controller = new AbortController();
    root.setAttribute('aria-busy', 'true');
    error.classList.add('d-none');
    const confirm = root.querySelector('[data-calendar-confirm]');
    confirm.disabled = true;
    try {
      const response = await fetch(`${root.dataset.url}?${params}`, {
        signal: controller.signal, headers: {'Accept': 'application/json'},
      });
      if (current !== sequence) return;
      if (!response.ok) throw new Error(response.status === 403 ? '没有查看此合同的权限。' : '预览加载失败，请检查选择或稍后重试。');
      const result = await response.json();
      if (current !== sequence) return;
      root.innerHTML = result.html;
      params.delete('format');
      history.replaceState(null, '', `${root.dataset.url}?${params}`);
    } catch (failure) {
      if (current !== sequence || failure.name === 'AbortError') return;
      error.textContent = failure.message;
      error.classList.remove('d-none');
      // Keep confirmation disabled until a successful refresh binds a new preview token.
    } finally {
      if (current === sequence) root.setAttribute('aria-busy', 'false');
    }
  }

  root.addEventListener('change', event => {
    if (event.target.matches('[data-calendar-change]')) refresh();
  });
  root.addEventListener('click', event => {
    const month = event.target.closest('[data-calendar-month]');
    const year = event.target.closest('[data-calendar-year]');
    const reload = event.target.closest('[data-calendar-refresh]');
    if (month) {
      event.preventDefault();
      const value = Number(month.dataset.calendarMonth);
      refresh({month: value, quarter: Math.floor((value - 1) / 3) + 1});
    } else if (year) {
      refresh({year: year.dataset.calendarYear});
    } else if (reload) {
      event.preventDefault();
      refresh();
    }
  });
  root.addEventListener('submit', event => {
    const submit = event.submitter;
    if (submit && submit.matches('[data-calendar-confirm]')) {
      if (root.getAttribute('aria-busy') === 'true') event.preventDefault();
      else root.setAttribute('aria-busy', 'true');
    }
  });
})();
