(() => {
  function update(typeSelect) {
    const form = typeSelect.closest('form');
    if (!form) return;
    form.querySelectorAll('[data-billing-rule-types]').forEach(field => {
      const visible = field.dataset.billingRuleTypes.split(' ').includes(typeSelect.value);
      const required = visible && field.dataset.billingRuleRequired === 'true';
      const row = field.closest('.row.mb-3');
      if (row) {
        row.hidden = !visible;
        row.classList.toggle('d-none', !visible);
      }
      field.disabled = !visible;
      field.required = required;
      field.setAttribute('aria-required', String(required));
      // NetBox uses TomSelect for choice fields; synchronize its visible control.
      if (field.tomselect) {
        field.tomselect.isRequired = required;
        if (visible) field.tomselect.enable();
        else field.tomselect.disable();
        field.tomselect.refreshState();
        field.tomselect.control_input.setAttribute('aria-required', String(required));
      }
      const label = row && row.querySelector('label');
      if (label) label.classList.toggle('required', required);
    });
  }

  function initialize() {
    document.querySelectorAll('[data-billing-rule-type]').forEach(update);
  }

  // HTMX can replace the form and execute this script again.
  if (!window.revenueBillingRuleFormLoaded) {
    window.revenueBillingRuleFormLoaded = true;
    document.addEventListener('change', event => {
      if (event.target.matches('[data-billing-rule-type]')) update(event.target);
    });
    document.addEventListener('DOMContentLoaded', initialize);
    document.addEventListener('htmx:afterSettle', initialize);
    document.addEventListener('reset', event => {
      if (event.target.querySelector('[data-billing-rule-type]')) setTimeout(initialize, 0);
    });
  }
  initialize();
})();
