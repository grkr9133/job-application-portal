({ prefix }) => {
  // Finds the fillable fields on this page that haven't been seen yet, tags each with
  // data-jp="<key>" (radio/checkbox options with data-jp-opt="<key>:<index>") and
  // describes them for the Python side.
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const textOf = (el) => (el ? norm(el.innerText || el.textContent) : '');
  // Visible text of an element, leaving out form controls and hidden helper/error text.
  const ownText = (el) => {
    const parts = [];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const parent = node.parentElement;
      if (!parent || parent.closest('select, option, textarea, button, script, style')) continue;
      if (parent.checkVisibility && !parent.checkVisibility()) continue;
      parts.push(node.nodeValue);
    }
    return norm(parts.join(' '));
  };
  const SKIP = new Set(['hidden', 'submit', 'button', 'reset', 'image', 'search', 'password', 'range', 'color']);
  const LABEL_TAGS = 'label, legend';
  const LABEL_LIKE = '[class*="label" i], [class*="question" i], [data-automation-id*="label" i], [data-qa*="label" i]';
  const LABELISH = `${LABEL_TAGS}, ${LABEL_LIKE}`;

  const shown = (el) => {
    if (!el || !el.isConnected) return false;
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const usable = (el, type) => {
    if (el.disabled || el.readOnly) return false;
    if (el.closest('[aria-hidden="true"]')) return false;
    if (shown(el)) return true;
    // Custom-styled file inputs, radios and checkboxes hide the real input behind a label.
    if (type === 'file' || type === 'radio' || type === 'checkbox') {
      if (el.labels && Array.from(el.labels).some(shown)) return true;
      return shown(el.parentElement);
    }
    return false;
  };
  const byIds = (ids) => norm((ids || '').split(/\s+/).map((id) => textOf(document.getElementById(id))).join(' '));
  const precedes = (a, b) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);

  const nearestLabel = (el) => {
    let node = el.parentElement;
    for (let depth = 0; node && depth < 4; depth++, node = node.parentElement) {
      // Real <label>/<legend> elements beat description text that merely looks like a label.
      for (const selector of [LABEL_TAGS, LABEL_LIKE]) {
        const found = Array.from(node.querySelectorAll(selector)).filter((c) => {
          if (c.contains(el) || !precedes(c, el) || c.querySelector('input, select, textarea')) return false;
          const t = ownText(c);
          return t && t.length < 400;
        });
        if (found.length) return ownText(found[found.length - 1]);
      }
    }
    return '';
  };
  const labelFor = (el) => {
    const byAria = byIds(el.getAttribute('aria-labelledby'));
    if (byAria) return byAria;
    if (el.labels && el.labels.length) {
      const t = norm(Array.from(el.labels).map(ownText).join(' '));
      if (t) return t;
    }
    if (el.name) {  // some forms point label[for] at the field's name instead of its id
      const byName = document.querySelector(`label[for="${CSS.escape(el.name)}"]`);
      if (byName && ownText(byName)) return ownText(byName);
    }
    const aria = norm(el.getAttribute('aria-label'));
    if (aria) return aria;
    return nearestLabel(el) || norm(el.getAttribute('placeholder') || el.getAttribute('title') || '');
  };
  const optionText = (el) => {
    if (el.labels && el.labels.length) {
      const t = ownText(el.labels[0]);
      if (t) return t;
    }
    const aria = norm(el.getAttribute('aria-label'));
    if (aria) return aria;
    const sib = el.nextElementSibling;
    if (sib && textOf(sib)) return textOf(sib);
    const parentText = el.parentElement ? ownText(el.parentElement) : '';
    if (parentText && parentText.length < 200) return parentText;
    return norm(el.value);
  };
  const groupQuestion = (els) => {
    const first = els[0];
    const fieldset = first.closest('fieldset');
    if (fieldset) {
      const legend = fieldset.querySelector('legend');
      if (legend && textOf(legend)) return textOf(legend);
    }
    const group = first.closest('[role="radiogroup"], [role="group"]');
    if (group) {
      const t = byIds(group.getAttribute('aria-labelledby')) || norm(group.getAttribute('aria-label'));
      if (t) return t;
    }
    const options = new Set(els.map(optionText));
    let node = first.parentElement;
    while (node && !els.every((e) => node.contains(e))) node = node.parentElement;
    for (let depth = 0; node && depth < 4; depth++, node = node.parentElement) {
      for (const selector of [LABEL_TAGS, LABEL_LIKE, 'p, h2, h3, h4, h5, span, div']) {
        const found = Array.from(node.querySelectorAll(selector)).filter((c) => {
          if (!precedes(c, first) || els.some((e) => c.contains(e)) || c.querySelector('input, select, textarea')) return false;
          const t = ownText(c);
          return t && t.length > 2 && t.length < 500 && !options.has(t);
        });
        if (found.length) return ownText(found[found.length - 1]);
      }
    }
    return norm(first.name);
  };
  const isRequired = (el, label) =>
    el.required || el.getAttribute('aria-required') === 'true' || !!el.closest('[aria-required="true"]') ||
    /[*✱]\s*$/.test(label) || /\(required\)/i.test(label);
  const clean = (label) => label.replace(/\s*[*✱]\s*$/, '').replace(/\s*\(required\)\s*$/i, '').trim();

  const containerIds = new Map();
  const groupName = (el) => {
    if (el.name) return el.name;
    const box = el.closest('[role="radiogroup"], [role="group"], fieldset');
    if (box) {
      if (!containerIds.has(box)) containerIds.set(box, `box${containerIds.size}`);
      return containerIds.get(box);
    }
    return el.id || `solo${Math.random()}`;
  };

  let n = window.__jpN || 0;
  const results = [];
  const groups = new Map();
  for (const el of document.querySelectorAll('input, textarea, select')) {
    if (el.hasAttribute('data-jp') || el.hasAttribute('data-jp-opt')) continue;
    const type = (el.tagName === 'INPUT' ? el.getAttribute('type') || 'text' : el.tagName).toLowerCase();
    if (SKIP.has(type)) continue;
    if (/captcha|honeypot/i.test(`${el.name || ''} ${el.id || ''}`)) continue;
    if (!usable(el, type)) continue;

    // Yes/No answered with toggle buttons that drive a hidden checkbox (Ashby and others).
    if (type === 'checkbox' || type === 'radio') {
      const buttons = el.parentElement
        ? Array.from(el.parentElement.querySelectorAll(':scope > button[aria-pressed], :scope > [role="button"][aria-pressed]'))
        : [];
      if (buttons.length >= 2) {
        const key = prefix + n++;
        el.setAttribute('data-jp', key);
        buttons.forEach((b, i) => b.setAttribute('data-jp-opt', `${key}:${i}`));
        const label = labelFor(el);
        const pressed = buttons.find((b) => b.getAttribute('aria-pressed') === 'true');
        results.push({
          key, kind: 'buttons', label: clean(label), required: isRequired(el, label),
          name: el.name || '', id: el.id || '', autocomplete: '', placeholder: '',
          value: pressed ? textOf(pressed) : '', options: buttons.map(textOf), multiple: false, accept: '',
        });
        continue;
      }
    }

    const grouped = type === 'radio' || (type === 'checkbox' && el.name &&
      document.querySelectorAll(`input[type="checkbox"][name="${CSS.escape(el.name)}"]`).length > 1);
    if (grouped) {
      const k = `${type}|${groupName(el)}`;
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(el);
      continue;
    }

    const label = labelFor(el);
    const role = (el.getAttribute('role') || '').toLowerCase();
    let kind = 'text';
    if (el.tagName === 'SELECT') kind = 'select';
    else if (el.tagName === 'TEXTAREA') kind = 'textarea';
    else if (role === 'combobox' || el.getAttribute('aria-autocomplete') === 'list') kind = 'combobox';
    else if (type === 'checkbox') kind = 'checkbox';
    else if (type === 'file') kind = 'file';
    else if (['email', 'tel', 'url', 'number', 'date'].includes(type)) kind = type;

    let value = '';
    if (kind === 'checkbox') value = el.checked ? 'checked' : '';
    else if (kind === 'file') value = el.files && el.files.length ? el.files[0].name : '';
    else if (kind === 'select') {
      const opt = el.options[el.selectedIndex];
      const t = opt ? norm(opt.text) : '';
      value = el.value && !/^(select|choose|please|--|—)/i.test(t) ? t : '';
    } else if (kind === 'combobox') {
      value = el.value || '';
      const box = el.closest('[class*="container" i], [class*="control" i]');
      const chosen = box && box.querySelector('[class*="single-value" i], [class*="singleValue" i]');
      if (chosen && textOf(chosen)) value = textOf(chosen);
    } else value = el.value || '';

    const key = prefix + n++;
    el.setAttribute('data-jp', key);
    results.push({
      key, kind, label: clean(label), required: isRequired(el, label),
      name: el.name || '', id: el.id || '', autocomplete: el.getAttribute('autocomplete') || '',
      placeholder: el.getAttribute('placeholder') || '', value,
      options: kind === 'select' ? Array.from(el.options).map((o) => norm(o.text)) : [],
      multiple: !!el.multiple, accept: el.getAttribute('accept') || '',
    });
  }

  for (const [k, els] of groups) {
    const kind = k.startsWith('radio') ? 'radio' : 'checkboxes';
    const key = prefix + n++;
    els.forEach((e, i) => e.setAttribute('data-jp-opt', `${key}:${i}`));
    const question = groupQuestion(els);
    results.push({
      key, kind, label: clean(question),
      required: els.some((e) => isRequired(e, '')) || /[*✱]\s*$/.test(question),
      name: els[0].name || '', id: '', autocomplete: '', placeholder: '',
      value: els.filter((e) => e.checked).map(optionText).join(' | '),
      options: els.map(optionText), multiple: kind === 'checkboxes', accept: '',
    });
  }
  window.__jpN = n;
  return results;
}
