(() => {
  const form = document.getElementById('settlement-form');
  if (!form) return;
  const sourceSelect = document.getElementById('id_settlement-source');
  let loading = false, loadError = false, requestVersion = 0;
  const allocationRows = () => Array.from(form.querySelectorAll('#rows-forms [data-form-row]'));
  const activeRows = () => allocationRows().filter(row => !row.querySelector('[name$="-DELETE"]').checked);
  const rowTarget = row => row.querySelector('[name$="-receivable_line"]') ||
    document.getElementById('id_rows-0-receivable_line');
  function prefill(row, overwrite = false) {
    const amount = row.querySelector('[data-settlement-amount]');
    const target = rowTarget(row);
    const source = row.querySelector('[name$="-invoice_line"]') || sourceSelect;
    const mapping = row.querySelector('[name$="-invoice_mapping"]');
    if (mapping) {
      Array.from(mapping.options).forEach(option => {
        option.hidden = Boolean(option.value && option.dataset.targetLine !== target?.value);
        if (option.hidden && option.selected) mapping.value = '';
      });
    }
    const balances = [target, source, mapping].filter(select => select?.value)
      .map(select => Number(select.selectedOptions[0]?.dataset.balance)).filter(Number.isFinite);
    if (activeRows().length === 1 && (!amount.value || overwrite) && balances.length) {
      amount.value = Math.max(0, Math.min(...balances)).toFixed(2);
    }
  }
  function update() {
    const cents = activeRows().reduce((sum, row) => sum + Math.round(
      Number(row.querySelector('[data-settlement-amount]').value || 0) * 100), 0);
    const only = form.querySelector('[name="settlement-register_only"]')?.checked;
    document.getElementById('allocation-total').textContent = only ? '0.00' : (cents / 100).toFixed(2);
    document.getElementById('allocation-card').hidden = Boolean(only);
    const button = document.getElementById('settlement-submit');
    button.textContent = only ? '仅保存记录，稍后关联' : button.dataset.normalLabel;
    button.disabled = loading || loadError;
    const sidebarBalance = document.getElementById('sidebar-target-balance');
    if (sidebarBalance) {
      const target = document.getElementById('id_rows-0-receivable_line');
      sidebarBalance.textContent = target?.selectedOptions[0]?.dataset.balance || '—';
      target.disabled = Boolean(only || allocationRows()[0]?.querySelector('[name$="-DELETE"]').checked);
    }
    form.querySelectorAll('[data-form-row]').forEach(row => {
      const deleted = row.querySelector('[name$="-DELETE"]').checked;
      row.classList.toggle('opacity-50', deleted);
      row.querySelectorAll('input, select').forEach(field => {
        if (field.name.endsWith('-DELETE')) return;
        field.disabled = deleted || Boolean(only && field.name.startsWith('rows-'));
      });
      const target = row.querySelector('[name$="-receivable_line"]');
      if (target && form.dataset?.fixedTarget) target.value = form.dataset.fixedTarget;
    });
  }
  function syncNewDetails() {
    if (form.dataset?.kind !== 'invoice' || form.dataset?.mode !== 'new') return;
    const choices = Array.from(document.querySelectorAll('#details-forms [data-form-row]'))
      .filter(row => !row.querySelector('[name$="-DELETE"]').checked).map(row => {
        const name = row.querySelector('[name$="-item_name"]');
        const index = Number(name.name.split('-')[1]) + 1;
        return [String(index), `#${index} ${name.value || '未命名明细'}`];
      });
    const template = document.getElementById('rows-empty');
    const selects = [...form.querySelectorAll('[name$="-new_line_no"]'),
      ...template.content.querySelectorAll('[name$="-new_line_no"]')];
    selects.forEach(select => {
      const value = select.value;
      select.replaceChildren(new Option('选择发票明细', ''),
        ...choices.map(([key, label]) => new Option(label, key)));
      select.value = choices.some(([key]) => key === value) ? value : '';
    });
  }
  function sourceOptions(details) {
    const template = document.getElementById('rows-empty');
    const selects = [...form.querySelectorAll('[name$="-invoice_line"]'),
      ...template.content.querySelectorAll('[name$="-invoice_line"]')];
    selects.forEach(select => {
      select.replaceChildren(new Option('选择发票明细', ''), ...details.map(detail => {
        const option = new Option(`#${detail.number} ${detail.name} · 可用 ${detail.available}`, detail.id);
        option.dataset.balance = detail.available;
        return option;
      }));
      if (details.length === 1 && Number(details[0].available) > 0) select.value = String(details[0].id);
    });
  }
  function showDetails(details) {
    const body = document.getElementById('source-detail-body');
    if (!body) return;
    body.replaceChildren();
    if (!details.length) {
      const cell = document.createElement('td');
      cell.colSpan = 4; cell.className = 'text-muted py-3';
      cell.textContent = sourceSelect.value ? '此发票没有可查看的明细，请打开原始发票补充明细或检查权限。' : '选择发票后，在此查看并选用明细。';
      const row = document.createElement('tr'); row.append(cell); body.append(row); return;
    }
    details.forEach(detail => {
      const row = document.createElement('tr');
      [`#${detail.number} ${detail.name}`, detail.amount, detail.available].forEach((text, index) => {
        const cell = document.createElement('td'); cell.textContent = text;
        if (index) cell.className = 'text-end'; row.append(cell);
      });
      const cell = document.createElement('td'); cell.className = 'text-end';
      const button = document.createElement('button'); button.type = 'button';
      button.className = 'btn btn-sm btn-outline-primary'; button.textContent = '使用此明细';
      button.dataset.useDetail = detail.id; button.disabled = Number(detail.available) <= 0;
      cell.append(button); row.append(cell); body.append(row);
    });
  }
  async function loadSource() {
    const version = ++requestVersion;
    const summary = document.getElementById('source-summary');
    const error = document.getElementById('source-load-error');
    error.hidden = true; loadError = false;
    if (form.dataset.kind === 'invoice') { sourceOptions([]); showDetails([]); }
    if (!sourceSelect.value) { loading = false; summary.hidden = true; update(); return; }
    loading = true; summary.hidden = false;
    const pendingLink = document.getElementById('source-record-link');
    pendingLink.textContent = '正在读取所选记录'; pendingLink.removeAttribute('href');
    document.getElementById('source-available').textContent = '加载中…';
    update();
    try {
      const url = new URL(location.href); url.searchParams.set('format', 'source');
      url.searchParams.set('source', sourceSelect.value);
      const response = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
      if (!response.ok) throw new Error('无法读取此记录，请检查权限后重新选择。');
      const data = await response.json();
      if (version !== requestVersion) return;
      const link = document.getElementById('source-record-link'); link.textContent = data.label; link.href = data.url;
      document.getElementById('source-available').textContent = data.available;
      if (form.dataset.kind === 'invoice') { sourceOptions(data.details); showDetails(data.details); }
      activeRows().forEach(row => prefill(row));
    } catch (failure) {
      if (version !== requestVersion) return;
      loadError = true; error.textContent = '加载失败，请重新选择记录后重试。'; error.hidden = false;
      summary.hidden = true;
    } finally {
      if (version === requestVersion) { loading = false; update(); }
    }
  }
  document.querySelectorAll('[data-add-form]').forEach(button => button.addEventListener('click', () => {
    const prefix = button.dataset.addForm;
    const total = document.getElementById(`id_${prefix}-TOTAL_FORMS`);
    const index = Number(total.value);
    if (index >= 100) return;
    const html = document.getElementById(`${prefix}-empty`).innerHTML
      .replaceAll('__prefix__', String(index)).replaceAll('__number__', String(index + 1));
    document.getElementById(`${prefix}-forms`).insertAdjacentHTML('beforeend', html);
    total.value = index + 1; syncNewDetails(); update();
  }));
  form.addEventListener('input', () => { syncNewDetails(); update(); });
  form.addEventListener('change', event => {
    const field = event.target;
    if (field === sourceSelect) return loadSource();
    if (field.name?.startsWith('rows-') && field.tagName === 'SELECT') {
      const row = field.closest('[data-form-row]') || allocationRows()[0];
      if (row) prefill(row);
    }
    syncNewDetails(); update();
  });
  document.getElementById('source-detail-body')?.addEventListener('click', event => {
    const button = event.target.closest('[data-use-detail]');
    if (!button) return;
    const rows = activeRows();
    const row = rows.find(row => !row.querySelector('[name$="-invoice_line"]').value) || rows[rows.length - 1];
    if (!row) return;
    row.querySelector('[name$="-invoice_line"]').value = button.dataset.useDetail;
    prefill(row); update(); row.querySelector('[data-settlement-amount]').focus();
  });
  document.getElementById('source-search')?.addEventListener('input', event => {
    const search = event.target.value.trim().toLowerCase();
    document.querySelectorAll('#id_settlement-source option').forEach(option => {
      option.hidden = Boolean(option.value && !option.selected && !option.textContent.toLowerCase().includes(search));
    });
  });
  form.addEventListener('submit', event => {
    if (loading || loadError) { event.preventDefault(); return; }
    document.getElementById('settlement-submit').disabled = true;
  });
  const available = document.getElementById('source-available');
  if (available && sourceSelect?.value) available.textContent = sourceSelect.selectedOptions[0]?.dataset.balance || '—';
  syncNewDetails(); update();
})();
