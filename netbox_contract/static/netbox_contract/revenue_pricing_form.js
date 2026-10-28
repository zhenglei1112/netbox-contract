(() => {
  function field(form, name) { return form.querySelector(`[name="${name}"]`); }
  function display(control, visible, required) {
    if (!control) return;
    const row = control.closest('.row.mb-3');
    if (row) { row.hidden = !visible; row.classList.toggle('d-none', !visible); }
    control.disabled = !visible;
    control.required = visible && required;
    control.setAttribute('aria-required', String(control.required));
    const label = row && row.querySelector('label');
    if (label) label.classList.toggle('required', control.required);
    if (control.tomselect) {
      control.tomselect.isRequired = control.required;
      if (visible) control.tomselect.enable(); else control.tomselect.disable();
      control.tomselect.refreshState();
      control.tomselect.control_input.setAttribute('aria-required', String(control.required));
    }
  }
  function select(control, value) {
    if (!control || control.value === value) return;
    if (control.tomselect) control.tomselect.setValue(value, true);
    else control.value = value;
  }
  function update(form) {
    const selector = form.querySelector('[data-pricing-selector]');
    if (!selector) return;
    const kind = selector.dataset.pricingSelector;
    const recurring = field(form, 'rule_type')?.value === 'recurring';
    const mode = kind === 'rule' && recurring ? 'recurring' : selector.value;
    form.querySelectorAll('[data-pricing-modes]').forEach(control => {
      let visible = control.dataset.pricingModes.split(' ').includes(mode);
      if (control.dataset.billingRuleTypes) {
        visible = visible && control.dataset.billingRuleTypes.split(' ').includes(field(form, 'rule_type')?.value);
      }
      let required = false;
      if (kind === 'line') required = true;
      else if (kind === 'rule') required = (control.name === 'fixed_amount' && mode === 'fixed') ||
        (control.name === 'milestone_percentage' && mode === 'percentage');
      else required = mode !== 'recurring';
      display(control, visible, required);
    });
    if (kind === 'rule') {
      const method = field(form, 'amount_method');
      display(method, !recurring, !recurring);
    }
  }

  async function read(control) {
    if (!control?.value || !control.dataset.pricingApi) return null;
    const selected = control.value;
    try {
      const response = await fetch(control.dataset.pricingApi.replace(/\/0\/$/, `/${encodeURIComponent(selected)}/`),
        {credentials: 'same-origin', headers: {Accept: 'application/json'}});
      if (!response.ok || selected !== control.value) return null;
      return await response.json();
    } catch (_) { return null; }
  }
  async function synchronize(control, changed) {
    const form = control.closest('form');
    if (!form) return;
    if (control.matches('[data-pricing-contract]') && changed) {
      const contract = await read(control);
      const mode = field(form, 'pricing_mode');
      if (contract && mode) {
        select(mode, ({milestone: 'fixed', order: 'fixed', recurring: 'unit'})[contract.contract_type] || '');
      }
    } else if (control.matches('[data-pricing-line]') && changed) {
      const line = await read(control);
      const method = field(form, 'amount_method');
      if (line && method) {
        const desired = 'fixed';
        select(method, desired);
      }
    }
    update(form);
  }
  function initialize() {
    document.querySelectorAll('form').forEach(form => {
      if (form.querySelector('[data-pricing-selector]')) update(form);
    });
  }
  if (!window.revenuePricingFormLoaded) {
    window.revenuePricingFormLoaded = true;
    document.addEventListener('change', event => {
      const control = event.target;
      const form = control.closest('form');
      if (!form || !form.querySelector('[data-pricing-selector]')) return;
      update(form);
      if (control.matches('[data-pricing-contract], [data-pricing-line]')) synchronize(control, true);
    });
    document.addEventListener('DOMContentLoaded', initialize);
    document.addEventListener('htmx:afterSettle', initialize);
    document.addEventListener('reset', () => setTimeout(initialize, 0));
  }
  initialize();
})();
