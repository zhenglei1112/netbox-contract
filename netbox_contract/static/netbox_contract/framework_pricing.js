/* Contract-local framework schedules. Import/export never writes to the server. */
(function () {
  'use strict';
  const methods = {fixed: '固定单价', tiered: '按规格分档', duration: '首班次及超时'};
  const units = {fault: '次（故障）', shift: '班次', device: '台', km: '公里', piece: '个'};
  const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);
  function parseSchedule(raw) {
    const value = JSON.parse(raw || '{}');
    if (!value || Array.isArray(value) || typeof value !== 'object') throw Error('收费标准必须为 JSON 对象。');
    if (!Object.keys(value).length) return value;
    if (value.schema_version !== 1 || value.kind !== 'framework') throw Error('仅支持版本1的框架代维收费标准。');
    if (!Array.isArray(value.services) || !Array.isArray(value.materials) ||
        value.services.length > 200 || value.materials.length > 200 ||
        !value.effective || !value.settlement) throw Error('缺少服务、材料、生效范围或结算规则。');
    const codes = new Set();
    for (const item of [...value.services, ...value.materials]) {
      if (!item || typeof item !== 'object' || Array.isArray(item) || typeof item.code !== 'string' ||
          typeof item.name !== 'string' || !own(units, item.unit)) {
        throw Error('收费项目的编码、名称或单位不正确。');
      }
      delete item.status; // Accept legacy JSON without retaining the retired key.
    }
    for (const group of ['services', 'materials']) {
      codes.clear();
      for (const item of value[group]) {
        const key = item.code.trim().toLowerCase();
        if (!key || codes.has(key)) throw Error('收费项目编码为空或重复。');
        codes.add(key);
        if (group === 'services' && (!own(methods, item.method) || !Array.isArray(item.tiers) ||
            item.tiers.length > 100 || item.tiers.some(t => !t || typeof t !== 'object'))) {
          throw Error('服务计费方式或档位格式不正确。');
        }
      }
    }
    return value;
  }
  function mount(root) {
    if (root.dataset.pricingReady) return;
    root.dataset.pricingReady = 'true';
    const readonly = root.dataset.readonly === 'true';
    const textarea = root.querySelector('textarea');
    const fields = root.querySelector('[data-pricing-fields]');
    const error = root.querySelector('[data-pricing-error]');
    const message = root.querySelector('[data-pricing-message]');
    const dialog = root.querySelector('[data-pricing-dialog]');
    const opener = root.querySelector('[data-pricing-open]');
    const summary = root.querySelector('[data-pricing-summary]');
    const initial = readonly ? document.getElementById(root.dataset.valueId).textContent : textarea.value;
    let schedule;
    let allowed = true;
    const expanded = new Set();
    let materialsOpen = false;
    let detailTab = 'services';
    let openingDraft;
    const count = root.querySelector('[data-pricing-count]');
    function openEditor() {
      if (dialog && !dialog.open) { openingDraft = textarea.value; dialog.showModal(); }
    }
    function updateSummary() {
      if (count) count.textContent = schedule?.services ? `服务 ${schedule.services.length} 项 · 额外材料 ${schedule.materials.length} 项` : '';
      if (!summary) return;
      if (!allowed) summary.textContent = '当前分类未启用框架代维收费';
      else if (!schedule || !Object.keys(schedule).length) summary.textContent = '尚未维护收费标准';
      else summary.textContent = `已配置：服务 ${schedule.services.length} 项，材料 ${schedule.materials.length} 项`;
    }
    const showError = e => {
      error.textContent = e.message || String(e); error.hidden = false; openEditor();
    };
    const clearError = () => { error.hidden = true; error.textContent = ''; };
    const save = () => {
      if (!readonly) textarea.value = JSON.stringify(schedule, null, 2);
      updateSummary();
    };
    opener?.addEventListener('click', openEditor);
    root.querySelector('[data-pricing-close]')?.addEventListener('click', () => dialog.close());
    dialog?.addEventListener('close', () => { updateSummary(); opener.focus(); });
    dialog?.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
    dialog?.addEventListener('keydown', event => {
      if (event.key === 'Enter' && event.target.tagName === 'INPUT') event.preventDefault();
    });
    root.querySelector('[data-pricing-done]')?.addEventListener('click', () => {
      try { apply(textarea.value); dialog.close(); } catch (e) { showError(e); }
    });
    function el(tag, text, cls) {
      const node = document.createElement(tag);
      if (text !== undefined) node.textContent = text;
      if (cls) node.className = cls;
      return node;
    }
    function button(parent, label, action, danger = false) {
      if (readonly) return;
      const node = el('button', label, `btn btn-sm btn-outline-${danger ? 'danger' : 'primary'} my-2 me-2`);
      node.type = 'button'; node.addEventListener('click', action); parent.append(node);
      return node;
    }
    function field(parent, obj, key, label, options = null, type = 'text', compact = false) {
      const wrap = el('div', undefined, 'mb-2');
      const title = el('label', label, 'form-label');
      wrap.append(title);
      const value = obj[key];
      let input;
      if (readonly) {
        const display = value == null || value === '' ? '—' : options ? (options[value] || String(value)) :
          type === 'checkbox' ? (value ? '是' : '否') : String(value);
        wrap.append(el('div', display, 'text-break'));
      } else {
        if (options) {
          input = el('select', undefined, 'form-select form-select-sm');
          for (const [v, text] of Object.entries(options)) { const o = el('option', text); o.value = v; input.append(o); }
          input.value = value ?? '';
        } else {
          input = el(type === 'textarea' ? 'textarea' : 'input', undefined,
            type === 'checkbox' ? 'form-check-input ms-2' : 'form-control form-control-sm');
          if (type !== 'textarea') input.type = type === 'decimal' ? 'text' : type;
          if (type === 'decimal') input.inputMode = 'decimal';
          if (type === 'checkbox') input.checked = value === true;
          else input.value = value ?? '';
        }
        input.setAttribute('aria-label', label);
        if (compact) {
          title.classList.add('visually-hidden');
          wrap.className = 'framework-pricing-cell';
          wrap.append(input);
        } else {
          title.append(input);
          title.classList.add('d-block');
        }
        input.addEventListener('input', () => {
          obj[key] = type === 'checkbox' ? input.checked :
            (type === 'decimal' || type === 'date') && input.value === '' ? null : input.value;
          save();
        });
        if (key === 'method') input.addEventListener('change', () => {
          // Preserve entered amounts until the user explicitly clears them; the server
          // rejects amounts that do not match the billing method instead of losing prices.
          render();
        });
      }
      parent.append(wrap);
      return input;
    }
    function grid(parent) { const node = el('div', undefined, 'd-flex gap-3 flex-wrap'); parent.append(node); return node; }
    function common(parent, item) {
      const g = grid(parent);
      field(g, item, 'code', '项目编码'); field(g, item, 'name', '服务/材料名称');
      field(g, item, 'unit', '计量单位', units);
    }
    const serviceDescriptions = {
      A1: ['A', '光缆故障处置', '通过闲置可用纤芯跳接实现业务恢复'],
      A2: ['A', '光缆故障处置', '通过纤芯直熔实现业务恢复'],
      A3: ['A', '光缆故障处置', '仅开展了临时代通光缆布放或在用光缆故障修复工作的其中之一'],
      A4: ['A', '光缆故障处置', '同时开展了临时代通光缆布放以及在用光缆故障修复、二次割接等工作'],
      B1: ['B', '盯防服务', ''], B2: ['B', '盯防服务', ''],
      C1: ['C', '空调保养', ''], D1: ['D', '巡检服务', ''],
      E1: ['E', '油机发电', ''], E2: ['E', '油机发电', ''], E3: ['E', '油机发电', ''],
    };
    function editorTable(parent, columns, className = '') {
      const wrap = el('div', undefined, 'table-responsive');
      const table = el('table', undefined, `table table-sm table-bordered framework-pricing-edit-table ${className}`);
      if (className.includes('framework-pricing-read-table')) {
        wrap.classList.add('framework-pricing-read-wrap');
        const cols = el('colgroup');
        for (const [key] of columns) cols.append(el('col', undefined, `framework-pricing-col-${key}`));
        table.append(cols);
      }
      const head = el('tr');
      for (const [key, label] of columns) {
        const cell = el('th', label, `framework-pricing-heading-${key}`); cell.setAttribute('scope', 'col'); head.append(cell);
      }
      const thead = el('thead'); thead.append(head); table.append(thead);
      const body = el('tbody'); table.append(body); wrap.append(table); parent.append(wrap);
      return body;
    }
    function editorRow(body, item, columns) {
      const row = el('tr'); body.append(row);
      for (const [key, label, options = null, type = 'text'] of columns) {
        const cell = el('td'); row.append(cell);
        if (key === 'actions') cell.className = 'framework-pricing-actions';
        else field(cell, item, key, label, options, type, true);
      }
      return row;
    }
    function serviceEditor(card, item) {
      const settings = el('details', undefined, 'framework-pricing-settings');
      settings.append(el('summary', '项目设置')); card.append(settings);
      common(settings, item);
      field(settings, item, 'method', '计费方式', methods);
      if (item.method === 'fixed') field(card, item, 'unit_price', '每计量单位单价', null, 'decimal');
      if (item.method === 'duration') {
        const columns = [
          ['base_hours', '首班次小时数（不足按首班计）', null, 'decimal'],
          ['base_price', '首班次费用', null, 'decimal'],
          ['overtime_price', '超时每小时费用', null, 'decimal'],
          ['overtime_rounding', '不足一小时处理', {pending:'待确认', pro_rata:'按实际时长', ceil_hour:'向上取整小时'}],
        ];
        editorRow(editorTable(card, columns), item, columns);
      }
      if (item.method === 'tiered') {
        const columns = [['label', '档位原文']];
        columns.push(['unit_price', '该档整次单价', null, 'decimal']);
        columns.push(['actions', '操作']);
        const body = editorTable(card, columns, 'framework-pricing-tiers');
        item.tiers.forEach((tier, ti) => {
          const row = editorRow(body, tier, columns);
          button(row.children[row.children.length - 1], '删除档位', () => { item.tiers.splice(ti, 1); save(); render(); }, true);
        });
        button(card, '增加档位', () => {
          item.tiers.push({label:'', min:null, max:null, min_inclusive:false, max_inclusive:true, unit_price:null}); save(); render();
        });
        const advanced = el('details', undefined, 'framework-pricing-settings');
        advanced.open = item.boundaries_confirmed === true;
        advanced.append(el('summary', '数值边界与分档依据（高级）')); card.append(advanced);
        field(advanced, item, 'tier_basis', '分档取值依据', {cores:'实际开展工作对应光缆芯数', max_cores:'临时代通与修复光缆芯数取最大值', specification:'其他规格（见说明）'});
        field(advanced, item, 'boundaries_confirmed', '已确认数值档位边界', null, 'checkbox');
        const boundaries = [['label', '档位原文'], ['min', '下限', null, 'decimal'], ['min_inclusive', '含下限', null, 'checkbox'],
          ['max', '上限（空为无上限）', null, 'decimal'], ['max_inclusive', '含上限', null, 'checkbox']];
        const boundaryBody = editorTable(advanced, boundaries);
        item.tiers.forEach(tier => editorRow(boundaryBody, tier, boundaries));
      }
    }
    function materialEditor(panel) {
      panel.append(el('p', '光缆按公里计价时，不能将米数直接乘单价。', 'text-muted'));
      const columns = [
        ['code', '项目编码'], ['name', '服务/材料名称'], ['specification', '材料规格型号'],
        ['unit', '计量单位', units],
        ['unit_price', '每计量单位单价', null, 'decimal'], ['actions', '操作'],
      ];
      const body = editorTable(panel, columns, 'framework-pricing-materials');
      schedule.materials.forEach((item, index) => {
        const row = editorRow(body, item, columns);
        const actions = row.children[row.children.length - 1];
        button(actions, '清空', () => { item.unit_price = null; save(); render(); })
          .setAttribute('aria-label', '清空材料单价');
        button(actions, '删除', () => { schedule.materials.splice(index, 1); save(); render(); }, true)
          .setAttribute('aria-label', '删除材料项目');
      });
      button(panel, '增加材料项目', () => {
        schedule.materials.push({code:'',name:'',specification:'',unit:'km',unit_price:null,notes:'',source:''}); save(); render();
      });
    }
    function description(item) { return own(serviceDescriptions, item.code) ? serviceDescriptions[item.code] : ['—', '其他服务', '']; }
    function money(value) {
      if (value == null || value === '') return '待填写';
      const parts = String(value).split('.');
      return `¥ ${parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${(parts[1] || '').padEnd(2, '0')}`;
    }
    function clearAmounts(item) {
      for (const key of ['unit_price', 'base_hours', 'base_price', 'overtime_price']) item[key] = null;
      item.tiers.forEach(tier => { tier.unit_price = null; });
    }
    function addService() {
      const item = {code:'',name:'',unit:'fault',method:'fixed',unit_price:null,
        tiers:[],tier_basis:'cores',boundaries_confirmed:false,base_hours:null,base_price:null,overtime_price:null,
        overtime_rounding:'pending',notes:'',source:''};
      schedule.services.push(item); expanded.add(item); save(); render();
    }
    function overviewEditor() {
      const columns = [['code','编号'], ['name','服务内容'], ['method','计费方式'], ['unit','单位'],
        ['price','单价维护 / 分档明细设定'], ['actions','操作']];
      const body = editorTable(fields, columns, 'framework-pricing-overview');
      schedule.services.forEach((item, index) => {
        const row = el('tr'); row.setAttribute('data-service-index', String(index)); body.append(row);
        row.append(el('td', item.code || '—', 'framework-pricing-code'));
        const name = el('td'); name.append(el('div', item.name || '新增服务项目', 'fw-semibold'), el('div', description(item)[2], 'framework-pricing-description'));
        row.append(name, el('td', methods[item.method], 'framework-pricing-method'), el('td', units[item.unit]));
        const price = el('td'); row.append(price);
        if (item.method === 'fixed') {
          const group = el('div', undefined, 'framework-pricing-price-input'); price.append(group);
          const input = field(group, item, 'unit_price', '每计量单位单价', null, 'decimal', true);
          input.placeholder = '未约定金额'; group.append(el('span', '元', 'text-muted'));
        } else if (item.method === 'tiered') {
          price.append(el('div', `已配置 ${item.tiers.length} 个规格分档`, 'framework-pricing-tier-summary'));
        } else price.append(el('div', `首${item.base_hours ?? '—'}小时 ${money(item.base_price)}；超时 ${money(item.overtime_price)}/小时`, 'framework-pricing-tier-summary'));
        const actions = el('td', undefined, 'framework-pricing-actions'); row.append(actions);
        const toggle = button(actions, expanded.has(item) ? '收起' : item.method === 'tiered' ? '展开档位' : '配置', () => {
          if (expanded.has(item)) expanded.delete(item); else expanded.add(item); render();
        });
        toggle.setAttribute('aria-expanded', String(expanded.has(item)));
        button(actions, '清空', () => { clearAmounts(item); save(); render(); }).setAttribute('aria-label', '清空本项目金额');
        button(actions, '删除', () => { schedule.services.splice(index, 1); expanded.delete(item); save(); render(); }, true).setAttribute('aria-label', '删除服务项目');
        if (expanded.has(item)) {
          const subrow = el('tr', undefined, 'framework-pricing-subrow');
          const cell = el('td'); cell.colSpan = columns.length;
          const content = el('div', undefined, 'framework-pricing-inline-editor');
          cell.append(content); subrow.append(cell); body.append(subrow); serviceEditor(content, item);
        }
      });
      const row = el('tr', undefined, 'framework-pricing-material-entry');
      row.append(el('td', '—'), el('td', '额外材料', 'fw-semibold'));
      const info = el('td', '使用乙方光缆或使用乙方临时光缆代通的（包括接头盒）'); info.colSpan = 2; row.append(info);
      row.append(el('td', `${schedule.materials.length} 项材料`));
      const actions = el('td', undefined, 'framework-pricing-actions'); row.append(actions);
      const toggle = button(actions, materialsOpen ? '收起材料' : '维护额外材料', () => { materialsOpen = !materialsOpen; render(); });
      toggle.setAttribute('aria-expanded', String(materialsOpen)); body.append(row);
      if (materialsOpen) {
        const subrow = el('tr', undefined, 'framework-pricing-subrow'); const cell = el('td'); cell.colSpan = columns.length;
        const content = el('div', undefined, 'framework-pricing-inline-editor');
        cell.append(content); subrow.append(cell); body.append(subrow); materialEditor(content);
      }
      button(fields, '增加服务项目', addService);
      field(fields, schedule, 'notes', '合同补充规则（多人盯防、结算次数、未列材料、边界等）', null, 'textarea');
    }
    function readonlyTable(materials) {
      const columns = materials ? [['code','编号'], ['name','材料名称'], ['specification','规格型号'], ['unit','单位'], ['price','约定单价']] :
        [['group','序号'], ['category','服务项目'], ['code','编号'], ['name','服务内容'], ['billing','计费'], ['unit','单位']];
      const body = editorTable(fields, columns, `framework-pricing-read-table framework-pricing-read-${materials ? 'materials' : 'services'}`);
      const items = materials ? schedule.materials : schedule.services;
      items.forEach((item, index) => {
        const row = el('tr'); body.append(row);
        if (!materials) {
          const group = description(item);
          if (index === 0 || description(items[index - 1])[1] !== group[1]) {
            let span = 1; while (index + span < items.length && description(items[index + span])[1] === group[1]) span++;
            group.slice(0, 2).forEach((text, groupIndex) => {
              const cell = el('td', text, `framework-pricing-group${groupIndex === 0 ? ' framework-pricing-sequence' : ''}`);
              cell.rowSpan = span; row.append(cell);
            });
          }
        }
        row.append(el('td', item.code, 'framework-pricing-code'));
        const name = el('td', item.name);
        row.append(name);
        const specs = el('td');
        if (materials) specs.textContent = item.specification || '—';
        else {
          specs.className = 'framework-pricing-billing-cell';
          const billing = el('div', undefined, 'framework-pricing-billing'); specs.append(billing);
          function charge(label, amount) {
            const line = el('div', undefined, 'framework-pricing-charge');
            line.append(el('span', label, 'framework-pricing-charge-label'), el('span', money(amount), 'framework-pricing-charge-amount'));
            billing.append(line);
          }
          if (item.method === 'tiered') {
            item.tiers.forEach(tier => {
              const bounds = item.boundaries_confirmed ? ` ${tier.min_inclusive ? '[' : '('}${tier.min ?? '无下限'}, ${tier.max ?? '无上限'}${tier.max_inclusive ? ']' : ')'}` : '';
              charge((tier.label + bounds).replace(/\s+/g, ' ').trim(), tier.unit_price);
            });
            if (!item.tiers.length) charge('分档单价', null);
          } else if (item.method === 'fixed') charge('单价', item.unit_price);
          else {
            charge(`首${item.base_hours ?? '—'}小时`, item.base_price);
            charge('超时 / 小时', item.overtime_price);
            billing.append(el('div', `不足小时：${{pending:'待确认',pro_rata:'按实际时长',ceil_hour:'向上取整小时'}[item.overtime_rounding]}`, 'framework-pricing-rounding'));
          }
        }
        row.append(specs, el('td', units[item.unit]));
        if (materials) row.append(el('td', money(item.unit_price), 'framework-pricing-price'));
      });
      if (!items.length) { const row = el('tr'); const cell = el('td', materials ? '未维护材料价格。' : '未维护服务项目。'); cell.colSpan = columns.length; row.append(cell); body.append(row); }
    }
    function render() {
      fields.replaceChildren();
      if (!schedule || !Object.keys(schedule).length) {
        fields.append(el('p', '尚未维护收费标准。建立收费表后逐项填写合同约定，未约定项目保持未约定。', 'text-muted')); return;
      }
      if (!readonly) { overviewEditor(); return; }
      const tabs = el('div', undefined, 'framework-pricing-tabs'); fields.append(tabs);
      for (const [key, label, count] of [['services','服务项目收费', `${schedule.services.length} 项服务`],
        ['materials','额外材料', `${schedule.materials.length} 项材料`], ['notes','合同补充规则','']]) {
        const tab = el('button', undefined, `framework-pricing-tab${detailTab === key ? ' is-active' : ''}`); tab.type = 'button';
        tab.append(el('span', label)); if (count) tab.append(el('span', count, 'framework-pricing-count'));
        tab.setAttribute('aria-pressed', String(detailTab === key)); tab.addEventListener('click', () => { detailTab = key; render(); }); tabs.append(tab);
      }
      if (detailTab === 'notes') field(fields, schedule, 'notes', '合同补充规则', null, 'textarea');
      else readonlyTable(detailTab === 'materials');
    }
    function apply(raw) {
      const parsed = parseSchedule(raw);
      expanded.clear(); materialsOpen = false; schedule = parsed; fields.inert = false; save(); render(); clearError();
    }
    try { schedule = parseSchedule(initial); save(); render(); updateSummary(); } catch (e) { showError(e); }
    root.querySelector('[data-pricing-apply]')?.addEventListener('click', () => { try { apply(textarea.value); } catch (e) { showError(e); } });
    root.querySelector('[data-pricing-create]')?.addEventListener('click', () => {
      if (schedule && Object.keys(schedule).length && !window.confirm('替换当前收费表为无价格的框架结构？')) return;
      apply(document.getElementById(root.dataset.templateId).textContent);
    });
    root.querySelector('[data-pricing-cancel]')?.addEventListener('click', () => {
      try { apply(openingDraft); } catch (e) { textarea.value = openingDraft; fields.inert = true; }
      dialog.close();
    });
    root.querySelector('[data-pricing-clear-prices]')?.addEventListener('click', () => {
      if (!schedule || !Object.keys(schedule).length || !window.confirm('清空所有服务和材料单价？项目及规格将保留，保存合同后生效。')) return;
      schedule.services.forEach(clearAmounts);
      schedule.materials.forEach(item => { item.unit_price = null; });
      save(); render();
    });
    root.querySelector('[data-pricing-clear]')?.addEventListener('click', () => {
      if (window.confirm('清空当前表单中的收费标准？保存合同后生效。')) apply('{}');
    });
    root.querySelector('[data-pricing-import]')?.addEventListener('change', async event => {
      const file = event.target.files[0]; if (!file) return;
      try {
        if (!allowed) throw Error('当前合同分类未启用框架代维收费。');
        if (file.size > 1024 * 1024) throw Error('收费标准文件不得超过1MB。');
        const raw = await file.text(); parseSchedule(raw);
        if (schedule && Object.keys(schedule).length && !window.confirm('用导入文件替换当前表单收费标准？')) return;
        apply(raw);
      } catch (e) { showError(e); } finally { event.target.value = ''; }
    });
    root.querySelector('[data-pricing-export]')?.addEventListener('click', () => {
      try {
        const value = parseSchedule(readonly ? JSON.stringify(schedule) : textarea.value);
        const blob = new Blob([JSON.stringify(value, null, 2)], {type:'application/json;charset=utf-8'});
        const url = URL.createObjectURL(blob); const link = el('a');
        link.href = url; link.download = 'framework-maintenance-pricing.json';
        link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); clearError();
      } catch (e) { showError(e); }
    });
    if (!readonly) {
      textarea.addEventListener('input', () => {
        fields.inert = true;
        showError(Error('JSON 原文已修改，请先点击“将 JSON 应用到界面”，或直接保存合同以进行服务端校验。'));
      });
      const profiles = JSON.parse(document.getElementById(root.dataset.profilesId).textContent);
      const typeName = textarea.name.replace(/maintenance_pricing$/, 'contract_type');
      const typeField = textarea.form?.elements.namedItem(typeName);
      function profileChanged() {
        allowed = profiles[typeField?.value] === 'framework';
        if (opener) opener.disabled = !allowed;
        updateSummary();
        fields.hidden = !allowed;
        const toolbar = root.querySelector('[data-pricing-toolbar]');
        toolbar.style.setProperty('display', allowed ? 'flex' : 'none', 'important');
        message.textContent = allowed ? '框架代维：逐项维护本合同单价，可从其他合同导出的 JSON 复用。' :
          '当前合同分类未启用框架代维收费，日常代维暂不支持。已有数据不会因切换分类被自动删除。';
      }
      typeField?.addEventListener('change', profileChanged);
      profileChanged();
      textarea.form?.addEventListener('submit', event => {
        try {
          const value = parseSchedule(textarea.value);
          if (!allowed && Object.keys(value).length) throw Error('此分类不支持框架收费，请调整分类或在 JSON 中清空收费标准。');
        } catch (e) { event.preventDefault(); showError(e); root.scrollIntoView({block:'center'}); }
      });
    }
  }
  function init() { document.querySelectorAll('[data-pricing-root]').forEach(mount); }
  // Export only the parser for isolated validation tests; browser data is never fetched.
  if (typeof module !== 'undefined' && module.exports) module.exports = {parseSchedule};
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
    document.addEventListener('htmx:load', init);
  }
}());
