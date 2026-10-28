(() => {
  if (window.revenueDatePickerLoaded) return;
  window.revenueDatePickerLoaded = true;

  // Use the same Flatpickr widget as purchasing contracts, with a local locale
  // so other NetBox forms retain their configured language.
  const chinese = {
    weekdays: {
      shorthand: ['日', '一', '二', '三', '四', '五', '六'],
      longhand: ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'],
    },
    months: {
      shorthand: ['一月', '二月', '三月', '四月', '五月', '六月',
        '七月', '八月', '九月', '十月', '十一月', '十二月'],
      longhand: ['一月', '二月', '三月', '四月', '五月', '六月',
        '七月', '八月', '九月', '十月', '十一月', '十二月'],
    },
    firstDayOfWeek: 1,
    rangeSeparator: ' 至 ',
    weekAbbreviation: '周',
    scrollTitle: '滚动切换',
    toggleTitle: '点击切换',
    yearAriaLabel: '年',
    monthAriaLabel: '月',
    hourAriaLabel: '时',
    minuteAriaLabel: '分',
    amPM: ['上午', '下午'],
  };
  const localized = new WeakSet();
  const selector = 'input[data-revenue-date-picker]';

  function enhance(input) {
    if (typeof window.flatpickr !== 'function') return;
    let picker = input._flatpickr;
    if (picker && localized.has(picker)) return;
    const options = {
      locale: chinese,
      dateFormat: 'Y-m-d',
      ariaDateFormat: 'Y年n月j日',
      allowInput: true,
      disableMobile: true,
    };
    // NetBox initializes date-picker fields on initial page load. Recreate a
    // native mobile instance to keep the calendar language consistent there too.
    if (picker && picker.isMobile) {
      picker.destroy();
      picker = null;
    }
    if (picker) picker.set(options);
    else picker = window.flatpickr(input, options);
    if (picker) {
      // Locale changes redraw days/months, but Flatpickr leaves the original
      // navigation accessibility labels and year tooltip in place.
      if (picker.currentYearElement) {
        picker.currentYearElement.setAttribute('aria-label', chinese.yearAriaLabel);
        picker.currentYearElement.setAttribute('title', chinese.scrollTitle);
      }
      if (picker.monthsDropdownContainer) {
        picker.monthsDropdownContainer.setAttribute('aria-label', chinese.monthAriaLabel);
      }
      localized.add(picker);
    }
  }

  function initialize() {
    document.querySelectorAll(selector).forEach(enhance);
  }

  document.addEventListener('DOMContentLoaded', initialize);
  document.addEventListener('htmx:afterSwap', initialize);
  document.addEventListener('htmx:afterSettle', initialize);
  // Also catches a widget that NetBox has recreated after navigation.
  document.addEventListener('focusin', event => {
    if (event.target.matches(selector)) enhance(event.target);
  });
  document.addEventListener('reset', event => {
    setTimeout(() => {
      event.target.querySelectorAll(selector).forEach(input => {
        if (input._flatpickr) input._flatpickr.setDate(input.value, false, 'Y-m-d');
      });
    }, 0);
  });
  if (document.readyState !== 'loading') initialize();
})();
