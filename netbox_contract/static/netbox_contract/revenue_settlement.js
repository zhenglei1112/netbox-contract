(() => {
  const form = document.getElementById('settlement-form');
  if (!form) return;
  function update() {
    let cents = 0;
    form.querySelectorAll('#rows-forms [data-form-row]').forEach(row => {
      if (!row.querySelector('[name$="-DELETE"]').checked) {
        cents += Math.round(Number(row.querySelector('[data-settlement-amount]').value || 0) * 100);
      }
    });
    document.getElementById('allocation-total').textContent = (cents / 100).toFixed(2);
    const only = form.querySelector('[name="settlement-register_only"]')?.checked;
    document.getElementById('allocation-card').hidden = Boolean(only);
    const button = document.getElementById('settlement-submit');
    button.textContent = only ? '仅保存记录，稍后关联' : button.dataset.normalLabel;
    form.querySelectorAll('[data-form-row]').forEach(row => {
      const deleted = row.querySelector('[name$="-DELETE"]').checked;
      row.classList.toggle('opacity-50', deleted);
      row.querySelectorAll('input, select').forEach(field => {
        if (field.name.endsWith('-DELETE')) return;
        field.disabled = deleted || Boolean(only && field.name.startsWith('rows-'));
      });
    });
  }
  document.querySelectorAll('[data-add-form]').forEach(button => button.addEventListener('click', () => {
    const prefix = button.dataset.addForm;
    const total = document.getElementById(`id_${prefix}-TOTAL_FORMS`);
    const index = Number(total.value);
    if (index >= 100) return;
    const html = document.getElementById(`${prefix}-empty`).innerHTML
      .replaceAll('__prefix__', String(index)).replaceAll('__number__', String(index + 1));
    document.getElementById(`${prefix}-forms`).insertAdjacentHTML('beforeend', html);
    total.value = index + 1;
    update();
  }));
  form.addEventListener('input', update);
  form.addEventListener('change', event => {
    const field = event.target;
    if (field.name?.startsWith('rows-') && field.tagName === 'SELECT') {
      const row = field.closest('[data-form-row]');
      const amount = row.querySelector('[data-settlement-amount]');
      const target = row.querySelector('[name$="-receivable_line"]');
      const source = row.querySelector('[name$="-invoice_line"]') || document.getElementById('id_settlement-source');
      const mapping = row.querySelector('[name$="-invoice_mapping"]');
      if (mapping) {
        Array.from(mapping.options).forEach(option => {
          option.hidden = Boolean(option.value && option.dataset.targetLine !== target.value);
          if (option.hidden && option.selected) mapping.value = '';
        });
      }
      const balances = [target, source, mapping].filter(select => select?.value)
        .map(select => Number(select.selectedOptions[0]?.dataset.balance)).filter(Number.isFinite);
      // Only a single target is safe to prefill: batch distribution stays explicit.
      if (form.querySelectorAll('#rows-forms [data-form-row]').length === 1 && !amount.value && balances.length) {
        amount.value = Math.max(0, Math.min(...balances)).toFixed(2);
      }
    }
    update();
  });
  document.getElementById('source-search')?.addEventListener('input', event => {
    const search = event.target.value.trim().toLowerCase();
    document.querySelectorAll('#id_settlement-source option').forEach(option => {
      option.hidden = Boolean(option.value && !option.selected && !option.textContent.toLowerCase().includes(search));
    });
  });
  document.getElementById('load-source')?.addEventListener('click', () => {
    const url = new URL(location.href);
    url.searchParams.set('source', document.getElementById('id_settlement-source').value);
    location.assign(url.href);
  });
  form.addEventListener('submit', () => {
    document.getElementById('settlement-submit').disabled = true;
  });
  update();
})();
