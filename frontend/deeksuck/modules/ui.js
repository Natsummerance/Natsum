let pagePortal=null;
export function setPortalRoot(root){pagePortal=root}
export function portalRoot(){return pagePortal || document.body}
const SVG_NS = 'http://www.w3.org/2000/svg';

export function h(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith('on') && typeof value === 'function') element.addEventListener(key.slice(2).toLowerCase(), value);
    else if (key === 'class') element.className = value;
    else if (key === 'dataset') Object.assign(element.dataset, value);
    else if (key === 'style' && typeof value === 'object') {
      // Custom properties (--token) are invisible to style[prop] assignment, so they need setProperty.
      for (const [prop, propValue] of Object.entries(value)) {
        if (prop.startsWith('--')) element.style.setProperty(prop, propValue);
        else element.style[prop] = propValue;
      }
    }
    else if (key === 'checked' || key === 'disabled' || key === 'selected') element[key] = Boolean(value);
    else if (key === 'value') element.value = value;
    else element.setAttribute(key, value === true ? '' : String(value));
  }
  const append = (child) => {
    if (child === null || child === undefined || child === false) return;
    if (Array.isArray(child)) child.forEach(append);
    else element.append(child instanceof Node ? child : document.createTextNode(String(child)));
  };
  children.forEach(append);
  return element;
}

const icons = {
  overview: ['M3 10.5 12 3l9 7.5', 'M5 9v12h5v-7h4v7h5V9'],
  chart: ['M4 3v17h17', 'M8 14v3', 'M13 9v8', 'M18 5v12'],
  key: ['M14.5 10a5.5 5.5 0 1 0-4.9 4.9L14 19h3v3h4v-4l-6.5-6.5'],
  models: ['M12 3 3 8l9 5 9-5-9-5Z', 'm3 12 9 5 9-5', 'm3 16 9 5 9-5'],
  spark: ['m12 3 2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4L12 3Z'],
  users: ['M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2', 'M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z', 'M22 21v-2a4 4 0 0 0-3-3.87', 'M16 3.13a4 4 0 0 1 0 7.75'],
  coin: ['M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20Z', 'M15 8a4 4 0 1 0 0 8'],
  queue: ['M8 6h13', 'M8 12h13', 'M8 18h13', 'M3 6h.01', 'M3 12h.01', 'M3 18h.01'],
  content: ['M4 3h16v18H4V3Z', 'M8 7h8', 'M8 11h8', 'M8 15h5'],
  book: ['M12 6.5C10.5 5 8.5 4.5 4 4.8V19c4.5-.3 6.5.2 8 1.7', 'M12 6.5C13.5 5 15.5 4.5 20 4.8V19c-4.5-.3-6.5.2-8 1.7', 'M12 6.5V20.7'],
  settings: ['M4 7h4m4 0h8M4 12h10m4 0h2M4 17h2m4 0h10', 'M8 5v4m6 1v4m-8 1v4'],
  speaker: ['M3 9h4l5-4v14l-5-4H3Z', 'M15.5 8.5a5 5 0 0 1 0 7', 'M18 5.5a9 9 0 0 1 0 13'],
  chevron: ['m9 5 7 7-7 7'],
  chevronDown: ['m6 9 6 6 6-6'],
  plus: ['M12 5v14', 'M5 12h14'],
  copy: ['M9 9h12v12H9V9Z', 'M15 9V3H3v12h6'],
  external: ['M15 3h6v6', 'm10 14 11-11', 'M21 14v7H3V3h7'],
  logout: ['M9 21H3V3h6', 'M8 12h13', 'm17 8 4 4-4 4'],
  close: ['m6 6 12 12', 'M18 6 6 18'],
  menu: ['M3 6h18', 'M3 12h18', 'M3 18h18'],
  refresh: ['M20 7a9 9 0 1 0 1 9', 'M20 2v6h-6'],
  send: ['m3 3 19 9-19 9 4-9-4-9Z', 'M7 12h15'],
  stop: ['M5 5h14v14H5V5Z'],
  check: ['m5 12 4 4L19 6'],
  clock: ['M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20Z', 'M12 6v6l4 2'],
  download: ['M12 3v12', 'm7 10 5 5 5-5', 'M4 16v5h16v-5'],
  upload: ['M12 16V3', 'm7 8 5-5 5 5', 'M4 16v5h16v-5'],
  eye: ['M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z', 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z'],
  audio: ['M4 10v4', 'M8 7v10', 'M12 4v16', 'M16 7v10', 'M20 10v4'],
  mic: ['M12 2a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z', 'M5 10v1a7 7 0 0 0 14 0v-1', 'M12 18v4', 'M8 22h8'],
  micOff: ['m2 2 20 20', 'M9 9v3a3 3 0 0 0 5.1 2.1', 'M15 9.3V5a3 3 0 0 0-5.7-1.3', 'M5 10v2a7 7 0 0 0 11.9 5', 'M19 10v2a7 7 0 0 1-.6 2.8', 'M12 18v4', 'M8 22h8'],
  phone: ['M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 1.9.7 2.8a2 2 0 0 1-.5 2.1L8.1 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.5 2.8.7a2 2 0 0 1 1.7 2Z'],
  captions: ['M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z', 'M7 11h2', 'M13 11h4', 'M7 15h4', 'M15 15h2'],
  group: ['M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2Z', 'M8 9h8', 'M8 13h5'],
  play: ['M6 4l14 8-14 8V4Z'],
  pause: ['M6 4h4v16H6Z', 'M14 4h4v16h-4Z'],
  step: ['M5 4l10 8-10 8V4Z', 'M19 5v14'],
  wand: ['M15 4V2', 'M15 16v-2', 'M8 9h2', 'M20 9h2', 'M17.8 11.8 19 13', 'M15 9h.01', 'M17.8 6.2 19 5', 'm3 21 9-9', 'M12.2 6.2 11 5'],
  trash: ['M3 6h18', 'M8 6V4h8v2', 'M19 6l-1 14H6L5 6'],
};

export function icon(name, size = 18) {
  const svg = document.createElementNS(SVG_NS, 'svg');
  for (const [key, value] of Object.entries({ width: size, height: size, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '1.7', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' })) svg.setAttribute(key, value);
  for (const d of icons[name] || icons.spark) {
    const path = document.createElementNS(SVG_NS, 'path'); path.setAttribute('d', d); svg.append(path);
  }
  return svg;
}

export function button(text, { kind = 'secondary', icon: name, ...props } = {}) {
  return h('button', { type: 'button', class: `button ${kind}`, title: text, ...props }, name && icon(name, 16), text);
}

export function iconButton(name, label, props = {}) {
  return h('button', { type: 'button', class: 'icon-button', title: label, 'aria-label': label, ...props }, icon(name));
}

export function field(label, control, hint) {
  const id = control.id || `field-${crypto.randomUUID()}`;
  control.id = id;
  if (hint) control.title = hint;
  return h('div', { class: 'field' }, h('label', { for: id }, label), control);
}

export function errorBox(message, retry) {
  return h('div', { class: 'error-state', role: 'alert' }, h('span', {}, message), retry && button('重试', { kind: 'text', onclick: retry, icon: 'refresh' }));
}

export function emptyState(title = '暂无数据', description, action) {
  return h('div', { class: 'empty-state' }, h('div', { class: 'empty-mark' }, icon('content', 24)), h('p', {}, title), description && h('span', {}, description), action);
}

export function loading(label = '正在加载…') { return h('div', { class: 'loading-state', role: 'status' }, h('span', { class: 'spinner' }), label); }
export function pageHeader(title, subtitle, action) { return h('div', { class: 'page-heading' }, h('div', {}, h('h1', {}, title), subtitle && h('p', {}, subtitle)), action); }
export function panel(title, content, action) { return h('section', { class: 'panel' }, title && h('div', { class: 'panel-heading' }, h('h2', {}, title), action), content); }

export function table(columns, rows, { empty = '暂无数据' } = {}) {
  if (!rows.length) return emptyState(empty);
  return h('div', { class: 'table-scroll' }, h('table', {},
    h('thead', {}, h('tr', {}, columns.map((column) => h('th', { scope: 'col', class: column.class }, column.label)))),
    h('tbody', {}, rows.map((row) => h('tr', {}, columns.map((column) => h('td', { class: column.class }, column.render ? column.render(row) : row[column.key] ?? '—'))))),
  ));
}

export function number(value, digits = 2) {
  if (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))) return '—';
  return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: digits }).format(Number(value));
}

export function date(value, short = false) {
  if (!value) return '—';
  const parsed = new Date(typeof value === 'number' && value < 1e12 ? value * 1000 : value);
  if (Number.isNaN(parsed.getTime())) return '—';
  return new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', ...(short ? {} : { year: 'numeric', hour: '2-digit', minute: '2-digit' }) }).format(parsed);
}

const states = {
  loaded: ['已加载', 'good'], available: ['可用', 'good'], ready: ['可用', 'good'], enabled: ['已启用', 'good'],
  running: ['运行中', 'blue'], busy: ['忙碌', 'blue'], queued: ['排队中', 'amber'], pending: ['等待中', 'amber'],
  unloaded: ['未加载', 'muted'], installed: ['本机已安装', 'muted'], disabled: ['未启用', 'muted'], owner_disabled: ['管理员已关闭', 'muted'],
  offline: ['服务离线', 'bad'], backend_offline: ['服务离线', 'bad'], 'backend-offline': ['服务离线', 'bad'], error: ['异常', 'bad'], failed: ['失败', 'bad'],
  complete: ['已完成', 'good'], completed: ['已完成', 'good'], succeeded: ['已完成', 'good'], success: ['已完成', 'good'], cancelled: ['已取消', 'muted'], canceled: ['已取消', 'muted'],
  'owner-disabled': ['管理员已关闭', 'muted'], unsupported: ['尚未接入', 'muted'], unknown: ['未知', 'muted'],
  needs_review: ['待核对', 'amber'], operation_pending: ['待核对', 'amber'], operation_unknown: ['待核对', 'amber'],
  registered: ['已发放', 'good'], revoked: ['已撤销', 'muted'], expired: ['已过期', 'muted'], active: ['有效', 'good'], reserved: ['已预留', 'amber'],
};

export function status(value, fallback = '未知') {
  const [label, color] = states[value] || [value || fallback, 'muted'];
  return h('span', { class: `status ${color}` }, h('span', { class: 'status-dot' }), label);
}

export function toast(message, kind = '') {
  const host = document.querySelector('#notifications');
  const item = h('div', { class: `toast ${kind}`, role: kind === 'error' ? 'alert' : 'status' }, icon(kind === 'error' ? 'close' : 'check', 16), message);
  host.append(item);
  window.setTimeout(() => item.remove(), kind === 'error' ? 6500 : 3500);
}

export async function copy(value) {
  try { await navigator.clipboard.writeText(String(value)); toast('已复制'); }
  catch { toast('复制失败，请手动选择并复制。', 'error'); }
}

export function dialog(title, content, { wide = false, onClose } = {}) {
  const sheet = h('dialog', { class: `dialog ${wide ? 'wide' : ''}`, 'aria-label': title });
  const close = () => sheet.close();
  sheet.append(h('div', { class: 'dialog-heading' }, h('h2', {}, title), iconButton('close', '关闭', { onclick: close })), content);
  sheet.addEventListener('click', (event) => { if (event.target === sheet) { const rect = sheet.getBoundingClientRect(); if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) close(); } });
  sheet.addEventListener('close', () => { onClose?.(); sheet.remove(); }, { once: true });
  portalRoot().append(sheet); sheet.showModal();
  return { element: sheet, close };
}

export function confirm(title, message, action = '确认') {
  return new Promise((resolve) => {
    let accepted = false;
    const sheet = dialog(title, h('div', { class: 'dialog-body' }, h('p', { class: 'dialog-message' }, message), h('div', { class: 'dialog-actions' }, button('取消', { onclick: () => sheet.close() }), button(action, { kind: 'danger', onclick: () => { accepted = true; sheet.close(); } }))), { onClose: () => resolve(accepted) });
  });
}

export function setBusy(buttonElement, busy, label) {
  buttonElement.disabled = busy;
  buttonElement.setAttribute('aria-busy', String(busy));
  if (label) buttonElement.textContent = label;
}

export function input(props = {}) { return h('input', { class: 'input', ...props }); }
export function select(options, props = {}) {
  return h('select', { class: 'input', ...props }, options.map((option) => h('option', { value: option.value, disabled: option.disabled, selected: option.selected }, option.label)));
}

export function artifactLink(artifact) {
  if (!artifact?.url) return null;
  let url;
  try { url = new URL(artifact.url, location.origin); }
  catch { return null; }
  if (url.origin !== location.origin || !['http:', 'https:'].includes(url.protocol)) return h('span', { class: 'muted' }, '产物地址不可用');
  return h('a', { href: url.href, class: 'artifact-link', target: '_blank', rel: 'noopener', title: '打开已生成的文件' }, icon('download', 15), artifact.name || artifact.filename || '查看产物');
}

export function metric(label, value, unit, hint) {
  return h('div', { class: 'metric', title: hint || label }, h('span', { class: 'metric-label' }, label), h('div', { class: 'metric-value' }, value, unit && h('small', {}, unit)));
}

export function artifactURL(value) {
  if (typeof value !== 'string' || !value.trim()) return null;
  try { const url = new URL(value, location.origin); return url.origin === location.origin && ['http:', 'https:'].includes(url.protocol) ? url.href : null; }
  catch { return null; }
}

export function jsonView(value) { return h('pre', { class: 'json-view' }, JSON.stringify(value, null, 2)); }
