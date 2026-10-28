(() => {
  const config = document.getElementById('revenue-project-choice-tones');
  if (!config) return;
  const tones = JSON.parse(config.textContent);

  function decorateChoices() {
    document.querySelectorAll('select[data-revenue-project-choice]').forEach(select => {
      const control = select.tomselect;
      if (!control) return;
      const choices = tones[select.dataset.revenueProjectChoice] || {};
      [control.control, control.dropdown].filter(Boolean).forEach(container => {
        container.querySelectorAll('.item[data-value], .option[data-value]').forEach(option => {
          if (!option.dataset.value) return;
          const tone = choices[option.dataset.value] || 'slate';
          // Wrap text only: preserve TomSelect's remove buttons, ARIA and event targets.
          Array.from(option.childNodes).forEach(node => {
            if (node.nodeType !== Node.TEXT_NODE || !node.textContent.trim()) return;
            const badge = document.createElement('span');
            badge.className = `badge revenue-project-badge revenue-project-badge--${tone}`;
            badge.textContent = node.textContent;
            node.replaceWith(badge);
          });
        });
      });
    });
  }

  // NetBox initializes and rebuilds selects during initial load and HTMX updates.
  // Child-list observation also covers opening dropdowns and adding/removing selections.
  const observer = new MutationObserver(decorateChoices);
  observer.observe(document.body, {childList: true, subtree: true});
  decorateChoices();
})();
