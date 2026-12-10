import { api, items } from './api.js';
import { mountUsageCharts, normalizeUsageRows } from './deepseek-charts.js';
import { mountDateFilter, resolveDateRange } from './deepseek-dates.js';
import {fillPersonaSelect, personaAvatar} from './personas.js';
import { h, icon, button, iconButton, input, select, field, pageHeader, metric, number, date, status, panel, table, loading, errorBox, emptyState, dialog, confirm, toast, copy, jsonView } from './ui.js';

export function resource(ctx, loader, draw) {
  const root = h('div');
  let revision = 0;
  const refresh = async ({ quiet = false } = {}) => {
    const current = ++revision;
    if (!quiet) root.replaceChildren(loading());
    try {
      const data = await loader();
      if (ctx.signal.aborted || current !== revision) return;
      root.replaceChildren(draw(data, refresh));
    } catch (error) {
      if (error.name === 'AbortError' || ctx.signal.aborted || current !== revision) return;
      root.replaceChildren(errorBox(error.message, () => refresh()));
    }
  };
  refresh();
  return { root, refresh };
}

export function overviewPage(ctx) {
  const view = resource(ctx, () => api('/api/overview', { signal: ctx.signal }), (data) => {
    const credits = data.credits || {};
    const usage = data.usage || {};
    const baseURL = sameOriginBase(data.api_base_url);
    const snippet = `curl ${baseURL}/chat/completions \\\n  -H "Authorization: Bearer $DEEKSUCK_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{"model":"<模型 ID>","messages":[{"role":"user","content":"你好"}]}'`;
    return h('div', {},
      h('div', { class: 'metric-grid' }, metric('可用余额', number(credits.balance), 'Credits', '账户当前可使用的 Credits'), metric('累计消费', number(credits.total_spent), 'Credits'), metric('赠送余额', number(credits.gift_balance), 'Credits')),
      h('div', { class: 'metric-detail' }, credits.reserved !== undefined && `已预留 ${number(credits.reserved)} Credits`, credits.updated_at && `更新于 ${date(credits.updated_at)}`),
      h('hr', { class: 'section-divider' }),
      h('div', { class: 'panel-heading', style: { padding: '0 0 18px' } }, h('h2', {}, data.usage_label || '用量概览'), button('查看用量', { kind: 'text', icon: 'chevron', onclick: () => ctx.navigate('usage') })),
      h('div', { class: 'metric-grid' }, metric('消费', number(usage.credits), 'Credits'), metric('请求数', number(usage.requests, 0), '次'), metric('Tokens', number(usage.total_tokens ?? usage.tokens, 0))),
      h('section', { class: 'connection-info', 'aria-label': 'API 接入' }, h('h2', {}, '开始接入'),
        h('div', {}, h('div', { class: 'small-label' }, 'Base URL'), h('div', { class: 'copy-line' }, h('code', { class: 'inline-code' }, baseURL), iconButton('copy', '复制 Base URL', { onclick: () => copy(baseURL) }))),
        h('div', {}, h('div', { class: 'row-actions' }, h('span', { class: 'small-label', style: { marginBottom: '0' } }, '使用自己的 API Key 和可用模型 ID'), button('管理 API Keys', { kind: 'text', onclick: () => ctx.navigate('keys') })), h('div', { class: 'code-block' }, h('pre', {}, snippet), iconButton('copy', '复制 curl 接入命令', { onclick: () => copy(snippet) }))),
      ),
    );
  });
  return h('div', {}, pageHeader('概览', null, button('充值', { onclick: () => ctx.navigate('billing'), title: '查看充值开放状态' })), view.root);
}

function sameOriginBase(value) {
  try { const url = new URL(value || '/v1', location.origin); if (!url.username && !url.password && (url.protocol === 'https:' || url.origin === location.origin || ['127.0.0.1','localhost','[::1]'].includes(url.hostname))) return url.href.replace(/\/$/, ''); } catch { /* use the current authenticated platform */ }
  return `${location.origin}/v1`;
}

export function usageQuery(range, { groupBy = 'model', keyId = '', timezone = 28800 } = {}) {
  if (!Number.isInteger(range?.startSec) || !Number.isInteger(range?.endSec) || range.endSec <= range.startSec) throw new RangeError('用量时间范围无效');
  if (!['model', 'key'].includes(groupBy)) throw new RangeError('用量分组无效');
  const query = new URLSearchParams({ start_timestamp: String(range.startSec), end_timestamp: String(range.endSec), timezone: String(timezone), group_by: groupBy });
  if (keyId !== '') query.set('key_id', String(keyId));
  return query;
}

export function usageSummary(data) {
  const summary = data?.summary || {};
  const rows = normalizeUsageRows(data);
  const total = (name) => rows.length && rows.every((row) => row[name] !== null && row[name] !== undefined && Number.isFinite(Number(row[name]))) ? rows.reduce((sum, row) => sum + Number(row[name]), 0) : undefined;
  return { credits: summary.credits ?? total('credits'), requests: summary.requests ?? total('requests'), total_tokens: summary.total_tokens ?? summary.tokens ?? total('total_tokens') };
}

export function usageKeyOptions(keys = [], query = '') {
  const search = String(query).trim().toLowerCase();
  const seen = new Set();
  const rows = (Array.isArray(keys) ? keys : []).filter((key) => key && key.id !== null && key.id !== undefined && String(key.id) !== '').map((key) => ({
    id: String(key.id), name: typeof key.name === 'string' && key.name ? key.name : '未命名', masked: typeof key.masked_key === 'string' ? key.masked_key : '',
  })).filter((key) => { if (seen.has(key.id)) return false; seen.add(key.id); return true; });
  if (!search) return [{ id: '', name: '全部', masked: '' }, ...rows];
  // The reference prefers name matches to matches in the displayed mask, and
  // preserves server order within either group. Never inspect a raw key field.
  const direct = rows.map((key, index) => ({ key, index, nameMatch: key.name.toLowerCase().includes(search), maskMatch: key.masked.toLowerCase().includes(search) }))
    .filter((item) => item.nameMatch || item.maskMatch).sort((left, right) => Number(right.nameMatch) - Number(left.nameMatch) || left.index - right.index).map((item) => item.key);
  if (direct.length) return direct;
  return rows.map((key, index) => {
    const mask = key.masked.toLowerCase(), first = mask.indexOf('*'), last = mask.lastIndexOf('*');
    const prefix = first > 0 ? mask.slice(0, first) : '', suffix = last >= 0 ? mask.slice(last + 1) : '';
    return { key, index, match: prefix && search.startsWith(prefix) && search.length > prefix.length ? prefix.length + (suffix && search.endsWith(suffix) ? suffix.length : 0) : 0 };
  }).filter((item) => item.match > 0).sort((left, right) => right.match - left.match || left.index - right.index).map((item) => item.key);
}

export function usageKeyPopupSize(count, loading = false) {
  return loading ? { width: 200, height: 296 } : { width: 280, height: 56 + Math.min(360, (Math.max(0, count) + 1) * 40) };
}

export function mountUsageKeyFilter(trigger, { keys = [], loading: initialLoading = false, onChange, signal } = {}) {
  let records = keys, isLoading = initialLoading, selected = '', opened = false, destroyed = false, openedWhileLoading = false, active = '';
  let visible = [], options = [], popup, search, list, positionTimer, popupObserver;
  const id = `usage-keys-${crypto.randomUUID()}`;
  const valueLabel = h('span', { class: 'usage-key-value' }, '全部');
  trigger.classList.add('usage-key-filter');
  trigger.setAttribute('role', 'button'); trigger.setAttribute('tabindex', '0'); trigger.setAttribute('aria-label', 'API Key 筛选');
  trigger.setAttribute('aria-haspopup', 'listbox'); trigger.setAttribute('aria-expanded', 'false'); trigger.setAttribute('aria-controls', id);
  trigger.replaceChildren(h('span', { class: 'usage-filter-label' }, 'API Key'), h('span', { class: 'usage-filter-divider', 'aria-hidden': true }), valueLabel, icon('chevronDown', 14));
  const updateTrigger = () => { valueLabel.textContent = selected ? usageKeyOptions(records).find((key) => key.id === selected)?.name || '未命名' : '全部'; };
  function position() {
    if (!opened || !popup) return;
    const rect = trigger.getBoundingClientRect();
    const viewport = window.visualViewport;
    const left = viewport?.offsetLeft || 0, top = viewport?.offsetTop || 0, width = viewport?.width || window.innerWidth, height = viewport?.height || window.innerHeight;
    popup.style.maxHeight = `${Math.max(0, height - 16)}px`; popup.style.maxWidth = `${Math.max(0, width - 16)}px`;
    const bounds = popup.getBoundingClientRect();
    const x = Math.max(left + 8, Math.min(rect.left, left + width - bounds.width - 8));
    const below = top + height - rect.bottom - 8, above = rect.top - top - 8;
    const y = below < bounds.height && above > below ? rect.top - bounds.height - 8 : rect.bottom + 8;
    popup.style.left = `${x}px`; popup.style.top = `${Math.max(top + 8, Math.min(y, top + height - bounds.height - 8))}px`;
  }
  function highlight(value, scroll = true, paint = true) {
    active = value;
    options.forEach((option) => option.classList.toggle('usage-key-option--active', paint && option.dataset.keyId === value));
    const current = options.find((option) => option.dataset.keyId === value);
    if (current) { search.setAttribute('aria-activedescendant', current.id); if (scroll) current.scrollIntoView?.({ block: 'nearest' }); }
    else search.removeAttribute('aria-activedescendant');
  }
  function close(restoreFocus = false) {
    if (!opened) return;
    opened = false; window.clearTimeout(positionTimer); popupObserver?.disconnect(); popupObserver = undefined; popup?.remove(); popup = search = list = undefined; options = [];
    trigger.classList.remove('usage-key-filter--open'); trigger.setAttribute('aria-expanded', 'false');
    document.removeEventListener('pointerdown', outside, true); document.removeEventListener('focusin', outsideFocus);
    window.removeEventListener('resize', resized); window.removeEventListener('scroll', scrolled, true);
    window.visualViewport?.removeEventListener('resize', position); window.visualViewport?.removeEventListener('scroll', scrolled);
    if (restoreFocus && !destroyed && !signal?.aborted) trigger.focus();
  }
  const choose = (value) => { const changed = selected !== value; selected = value; updateTrigger(); close(true); if (changed) onChange?.(value); };
  function renderOptions() {
    if (!opened) return;
    visible = usageKeyOptions(records, search.value);
    options = visible.map((key, index) => {
      const mark = h('span', { class: 'usage-key-option-check', 'aria-hidden': true }, icon('check', 16));
      mark.hidden = key.id !== selected;
      return h('div', { class: 'usage-key-option', id: `${id}-option-${index}`, role: 'option', 'aria-selected': String(key.id === selected), dataset: { keyId: key.id },
        onpointermove: () => highlight(key.id, false), onclick: () => choose(key.id) },
      h('span', { class: 'usage-key-option-label' }, h('span', { class: 'usage-key-option-name' }, key.name), key.masked && h('span', { class: 'usage-key-option-mask' }, key.masked)), mark);
    });
    list.replaceChildren(...options);
    if (!visible.length) list.append(h('div', { class: 'usage-key-empty', role: 'status' }, '未搜索到相关结果'));
    if (isLoading) list.append(h('div', { class: 'usage-key-loading', role: 'status' }, h('span', { class: 'spinner' }), '正在加载…'));
    const focused = visible.some((key) => key.id === active) ? active : visible.some((key) => key.id === selected) ? selected : visible[0]?.id;
    highlight(focused, false, false);
    const expanded = !openedWhileLoading || !isLoading, size = usageKeyPopupSize(usageKeyOptions(records).length - 1, !expanded);
    popup.classList.toggle('usage-key-popup--expanded', expanded); popup.style.height = `${size.height}px`; popup.setAttribute('aria-busy', String(isLoading));
    position(); window.clearTimeout(positionTimer); positionTimer = window.setTimeout(position, expanded && openedWhileLoading ? 810 : 0);
  }
  function keydown(event) {
    if (event.isComposing) return;
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(true); return; }
    if (event.key === 'Tab') { close(true); return; }
    if (!['ArrowDown', 'ArrowUp', 'Enter', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    if (event.key === 'Enter') { if (visible.some((key) => key.id === active)) choose(active); return; }
    if (!visible.length) return;
    const index = visible.findIndex((key) => key.id === active);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? visible.length - 1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + visible.length) % visible.length;
    highlight(visible[next].id);
  }
  function open() {
    if (opened || destroyed || signal?.aborted) return;
    opened = true; openedWhileLoading = isLoading; active = selected;
    search = input({ class: 'usage-key-search', type: 'text', placeholder: '搜索 API Key...', 'aria-label': '搜索 API Key', role: 'combobox', 'aria-autocomplete': 'list', 'aria-controls': id, 'aria-expanded': 'true', autocomplete: 'off', spellcheck: false });
    const lens = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    for (const [name, value] of Object.entries({ width: 16, height: 16, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '1.7', 'stroke-linecap': 'round', 'aria-hidden': 'true' })) lens.setAttribute(name, value);
    const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle'); circle.setAttribute('cx', '10.5'); circle.setAttribute('cy', '10.5'); circle.setAttribute('r', '6.5');
    const handle = document.createElementNS('http://www.w3.org/2000/svg', 'path'); handle.setAttribute('d', 'm15.5 15.5 4.5 4.5'); lens.append(circle, handle);
    list = h('div', { class: 'usage-key-options', id, role: 'listbox', 'aria-label': 'API Keys' });
    popup = h('div', { class: 'usage-key-popup ds-ref-controls', onkeydown: keydown }, h('div', { class: 'usage-key-search-row' }, lens, search), h('div', { class: 'usage-key-option-body' }, list));
    search.addEventListener('input', renderOptions); popup.addEventListener('transitionend', position);
    document.body.append(popup); trigger.classList.add('usage-key-filter--open'); trigger.setAttribute('aria-expanded', 'true');
    renderOptions(); search.focus({ preventScroll: true });
    if (typeof ResizeObserver !== 'undefined') { popupObserver = new ResizeObserver(position); popupObserver.observe(popup); }
    document.addEventListener('pointerdown', outside, true); document.addEventListener('focusin', outsideFocus);
    window.addEventListener('resize', resized); window.addEventListener('scroll', scrolled, true);
    window.visualViewport?.addEventListener('resize', position); window.visualViewport?.addEventListener('scroll', scrolled);
  }
  function outside(event) { if (!trigger.contains(event.target) && !popup?.contains(event.target)) close(); }
  function outsideFocus(event) { if (!trigger.contains(event.target) && !popup?.contains(event.target)) close(); }
  function resized() { close(); }
  function scrolled(event) { if (!(event.target instanceof Node) || !popup?.contains(event.target)) position(); }
  const clickTrigger = () => opened ? close() : open();
  const triggerKeydown = (event) => {
    if (['Enter', ' ', 'ArrowDown', 'ArrowUp'].includes(event.key)) { event.preventDefault(); if (!opened) open(); else if (event.key.startsWith('Arrow')) { search.focus(); keydown(event); } else close(); }
    else if (event.key === 'Escape') { event.preventDefault(); close(true); }
  };
  trigger.addEventListener('click', clickTrigger); trigger.addEventListener('keydown', triggerKeydown);
  const controller = { get value() { return selected; }, set value(next) { selected = String(next ?? ''); updateTrigger(); if (opened) renderOptions(); },
    updateKeys(next, { loading = false } = {}) { records = Array.isArray(next) ? next : []; isLoading = loading; updateTrigger(); renderOptions(); },
    destroy() { if (destroyed) return; destroyed = true; close(); trigger.removeEventListener('click', clickTrigger); trigger.removeEventListener('keydown', triggerKeydown); signal?.removeEventListener('abort', controller.destroy); },
  };
  if (signal?.aborted) controller.destroy(); else signal?.addEventListener('abort', controller.destroy, { once: true });
  return controller;
}

export function usagePage(ctx) {
  const timezone = 28800;
  let groupBy = 'model';
  let requestController, revision = 0, balanceRevision = 0, lastData;
  const dateTrigger = h('button', { type: 'button', 'aria-label': '时间范围' });
  const keyFilter = h('div', { 'data-filter-item': 'key', title: '只查看指定 API Key 的用量' });
  const key = mountUsageKeyFilter(keyFilter, { loading: true, signal: ctx.signal, onChange: () => refresh() });
  const accountBalances = h('div', { class: 'usage-account-balances usage-metrics', 'aria-label': '账户余额', dataset: { usageFontSize: 'default' } });
  const drawBalances = (credits = {}) => {
    const balance = metric('充值余额', number(credits.balance), 'Credits');
    balance.querySelector('.metric-value').append(button('充值', { class: 'button usage-recharge', title: '查看充值开放状态', onclick: () => ctx.navigate('billing') }));
    accountBalances.replaceChildren(balance, metric('累计消费', number(credits.total_spent), 'Credits'), metric('赠送余额', number(credits.gift_balance), 'Credits'));
  };
  drawBalances();
  const metrics = h('div', { class: 'usage-metrics', 'aria-label': '用量汇总', dataset: { usageFontSize: 'default' } });
  const chartHost = h('div');
  const details = h('section', { class: 'panel usage-details page-section', 'aria-label': '用量明细' });
  const notice = h('div', { class: 'usage-notice', 'aria-live': 'polite' });
  const modelGroup = h('button', { type: 'button', 'aria-pressed': 'true', onclick: () => changeGroup('model') }, '按模型');
  const keyGroup = h('button', { type: 'button', 'aria-pressed': 'false', onclick: () => changeGroup('key') }, '按 API Key');
  const groupIndicator = h('span', { class: 'usage-group-indicator', 'aria-hidden': true }, h('span', {}, '按模型'));
  const group = h('div', { class: 'usage-group', role: 'group', 'aria-label': '消费分组' }, groupIndicator, modelGroup, keyGroup);
  const result = h('div', { class: 'usage-result' }, metrics, chartHost, details);
  const clear = h('button', { type: 'button', class: 'usage-clear', 'data-filter-item': 'clear', hidden: true, onclick: () => { dateFilter.setValue('last30Days'); key.value = ''; refresh(); } }, '清除筛选');
  const refreshButton = iconButton('refresh', '刷新用量', { onclick: () => { refresh(); refreshBalances(); } });
  const toolbar = h('div', { class: 'usage-toolbar' }, h('div', { class: 'usage-filters' }, h('span', { 'data-filter-item': 'date' }, dateTrigger), keyFilter, clear), h('div', { class: 'usage-timezone' }, h('span', { title: '按 UTC+08:00 的自然日统计；结束时间不包含在范围内' }, 'UTC+08:00'), refreshButton));
  const root = h('div', { class: 'usage-page ds-ref-controls', 'aria-busy': 'true' }, pageHeader('用量信息'), accountBalances, toolbar, notice, result);
  const dateFilter = mountDateFilter(dateTrigger, { initial: 'last30Days', timezone, onChange: () => refresh() });
  const charts = mountUsageCharts(chartHost, { series: [], timezone }, { groupBy: 'model', onError: (error) => { if (!ctx.signal.aborted) notice.replaceChildren(errorBox(error.message, () => refresh())); }, onCategoryClick: ({ date: selected }) => {
    if (lastData?.bucket && !['day', 'daily', '1d', 86400, '86400'].includes(lastData.bucket)) return;
    dateFilter.setValue({ kind: 'custom', startDate: selected, endDate: selected }); refresh();
  } });
  chartHost.querySelector('.ds-ref-chart-card--cost .ds-ref-chart-heading').append(group);
  charts.ready.catch(() => {});
  function changeGroup(value) {
    if (groupBy === value) return;
    groupBy = value;
    modelGroup.setAttribute('aria-pressed', String(value === 'model')); keyGroup.setAttribute('aria-pressed', String(value === 'key'));
    group.classList.toggle('usage-group--key', value === 'key'); groupIndicator.firstChild.textContent = value === 'key' ? '按 API Key' : '按模型';
    refresh();
  }
  // The observed control also allows dragging between the two group choices.
  let groupPointer;
  const pickGroup = (event) => { const split = modelGroup.getBoundingClientRect().right; changeGroup(event.clientX < split ? 'model' : 'key'); };
  group.addEventListener('pointerdown', (event) => { if (event.button !== 0) return; groupPointer = event.pointerId; group.setPointerCapture?.(event.pointerId); group.classList.add('usage-group--dragging'); pickGroup(event); });
  group.addEventListener('pointermove', (event) => { if (groupPointer === event.pointerId) pickGroup(event); });
  const endGroupDrag = () => { groupPointer = undefined; group.classList.remove('usage-group--dragging'); };
  group.addEventListener('pointerup', endGroupDrag); group.addEventListener('pointercancel', endGroupDrag); group.addEventListener('lostpointercapture', endGroupDrag);
  function adaptSummary() {
    if (ctx.signal.aborted) return;
    for (const group of [accountBalances, metrics]) {
      if (!group.isConnected || group === metrics && result.hidden) continue;
      const values = [...group.querySelectorAll('.metric-value')];
      values.forEach((element) => { element.style.flexWrap = 'nowrap'; });
      // Source summary layout shares one font step across all amount cards.
      for (const size of ['default', 'size24', 'size20', 'size16']) {
        group.dataset.usageFontSize = size;
        if (values.every((element) => element.scrollWidth <= element.clientWidth + 1)) break;
      }
      values.forEach((element) => { if (element.scrollWidth > element.clientWidth + 1) element.style.flexWrap = 'wrap'; });
    }
  }
  let summaryWidth;
  const summaryObserver = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver((entries) => {
    const width = entries[0]?.contentRect.width;
    if (width !== summaryWidth) { summaryWidth = width; adaptSummary(); }
  });
  summaryObserver?.observe(metrics);
  summaryObserver?.observe(accountBalances);
  document.fonts?.ready.then(adaptSummary);
  function draw(data) {
    const summary = usageSummary(data), currency = data.currency || 'Credits';
    metrics.replaceChildren(metric('消费金额', number(summary.credits, 4), currency), metric('API 请求次数', number(summary.requests, 0)), metric('Tokens', number(summary.total_tokens, 0)));
    adaptSummary();
    charts.update(data, { groupBy: groupBy === 'key' ? 'apiKey' : 'model' });
    details.replaceChildren(h('div', { class: 'panel-heading' }, h('h2', {}, '用量明细'), h('span', { class: 'read-only-label' }, data.total !== undefined ? `共 ${number(data.total, 0)} 条` : '')),
      table([
        { label: '时间', render: (row) => date(row.created_at) },
        { label: '模型', render: (row) => h('span', { class: 'mono' }, row.model || '—') },
        { label: 'API Key', key: 'key_name' },
        { label: '输入 / 输出 Tokens', render: (row) => `${number(row.input_tokens, 0)} / ${number(row.output_tokens, 0)}` },
        { label: '消费', render: (row) => `${number(row.credits, 4)} ${currency}` },
        { label: '状态', render: (row) => status(row.status) },
      ], items(data), { empty: '此时间范围内暂无用量' }));
  }
  async function refresh() {
    if (ctx.signal.aborted) return;
    const current = ++revision;
    requestController?.abort(); requestController = new AbortController();
    const filter = dateFilter.getValue();
    const range = resolveDateRange(filter, timezone);
    clear.hidden = filter.kind === 'preset' && filter.preset === 'last30Days' && !key.value;
    root.setAttribute('aria-busy', 'true'); refreshButton.disabled = true;
    notice.replaceChildren(loading('正在获取用量…'));
    if (!lastData) result.hidden = true;
    try {
      const data = await api(`/api/usage?${usageQuery(range, { groupBy, keyId: key.value, timezone })}`, { signal: requestController.signal });
      if (ctx.signal.aborted || current !== revision) return;
      lastData = { ...data, timezone: data.timezone ?? timezone };
      result.hidden = false; draw(lastData); notice.replaceChildren(); charts.resize();
    } catch (error) {
      if (error.name === 'AbortError' || ctx.signal.aborted || current !== revision) return;
      notice.replaceChildren(errorBox(error.message, () => refresh()));
      result.hidden = true;
    } finally {
      if (current === revision && !ctx.signal.aborted) { root.setAttribute('aria-busy', 'false'); refreshButton.disabled = false; }
    }
  }
  ctx.signal.addEventListener('abort', () => { revision++; requestController?.abort(); dateFilter.destroy(); charts.destroy(); summaryObserver?.disconnect(); }, { once: true });
  api('/api/keys', { signal: ctx.signal }).then((data) => {
    if (ctx.signal.aborted) return;
    key.updateKeys(items(data));
  }).catch((error) => { if (error.name !== 'AbortError' && !ctx.signal.aborted) { keyFilter.title = `API Key 列表未能加载：${error.message}`; key.updateKeys([]); } });
  function refreshBalances() {
    const current = ++balanceRevision;
    api('/api/overview', { signal: ctx.signal }).then((data) => {
      if (ctx.signal.aborted || current !== balanceRevision) return;
      accountBalances.removeAttribute('title'); drawBalances(data.credits || {}); adaptSummary();
    }).catch((error) => { if (error.name !== 'AbortError' && !ctx.signal.aborted && current === balanceRevision) accountBalances.title = `账户余额未能加载：${error.message}`; });
  }
  refreshBalances();
  refresh();
  return root;
}

export function keysPage(ctx) {
  const view = resource(ctx, async () => {
    const [keys, cards] = await Promise.all([api('/api/keys', {signal:ctx.signal}), api('/api/personas', {signal:ctx.signal})]);
    return {...keys, personas:items(cards)};
  }, (data, refresh) => panel(null, table([
    { label: '名称', render: (row) => h('div', {}, row.name || '未命名', row.masked_key && h('div', { class: 'cell-secondary mono' }, row.masked_key)) },
    { label: '额度', render: (row) => h('div', {}, row.quota === null ? '账户额度' : `${number(row.quota)} Credits`, (row.used_credits ?? row.used) !== undefined && h('div', { class: 'cell-secondary' }, `已用 ${number(row.used_credits ?? row.used)} Credits`)) },
    { label: '模型范围', render: (row) => modelTags(row.models) },
    { label: '预加载角色', render: row => {
      const picker=h('select',{class:'input','aria-label':`${row.name || 'API Key'}的人设`,disabled:row.status==='revoked',title:'仅对聊天接口生效；每次调用自动加载人设，不影响图像或媒体任务'});
      fillPersonaSelect(picker,data.personas,row.persona?.id);
      const wrap=h('div',{class:'key-persona-control'},row.persona&&personaAvatar(row.persona),picker);
      picker.addEventListener('change',async()=>{
        const next=picker.value;picker.disabled=true;
        try{await api(`/api/keys/${encodeURIComponent(row.id)}/persona`,{method:'PATCH',body:{persona_id:next||null},signal:ctx.signal});toast(next?'API 人设已绑定':'API 人设已解除');refresh({quiet:true});}
        catch(error){if(error.name!=='AbortError'){picker.value=row.persona?.id||'';toast(error.message,'error');picker.disabled=false;}}
      });return wrap;
    }},
    { label: '有效期', render: (row) => row.expires_at && !(Number(row.expires_at) <= 0) ? date(row.expires_at) : '长期有效' },
    { label: '状态', render: (row) => status(row.status || (row.revoked ? 'revoked' : row.enabled === false ? 'disabled' : null)) },
    { label: '操作', render: (row) => button('撤销', { kind: 'text', class: 'button text small', disabled: row.status === 'revoked' || row.revoked, title: '撤销后此 Key 无法继续调用', onclick: async (event) => {
      const trigger = event.currentTarget;
      if (!await confirm('撤销 API Key', `确认撤销「${row.name || row.id}」？使用此 Key 的应用将无法继续请求。`, '撤销')) return;
      trigger.disabled = true;
      try { await api(`/api/keys/${encodeURIComponent(row.id)}`, { method: 'DELETE' }); toast('API Key 已撤销'); refresh({ quiet: true }); }
      catch (error) { toast(error.message, 'error'); trigger.disabled = false; }
    } }) },
  ], items(data), { empty: '还没有 API Key' })));
  return h('div', {}, pageHeader('API Keys', '用于应用接入；请妥善保管密钥。', h('div', { class: 'row-actions' }, button('按 Key 查看用量', { kind: 'text', onclick: () => ctx.navigate('usage') }), button('创建 API Key', { kind: 'primary', icon: 'plus', onclick: () => createKey(ctx, () => view.refresh({ quiet: true })) }))), view.root);
}

function modelTags(models) {
  if (!Array.isArray(models) || !models.length) return h('span', { class: 'muted' }, '账户允许的模型');
  return h('div', { class: 'tag-list' }, models.map((model) => h('span', { class: 'tag mono' }, typeof model === 'string' ? model : model.id)));
}

function createKey(ctx, refresh) {
  const persona = h('select', {class:'input','aria-label':'API 预加载角色',disabled:true},h('option',{value:''},'正在加载角色…'));
  let personaLoadError='';
  const name = input({ name: 'name', required: true, maxlength: 50, placeholder: '输入便于识别的名称', autocomplete: 'off' });
  const quota = input({ name: 'quota', type: 'number', min: '0', step: '0.01', disabled: true, placeholder: '请输入额度' });
  const accountQuota = input({ type: 'checkbox', class: '', checked: true, onchange: () => { quota.disabled = accountQuota.checked; quota.required = !accountQuota.checked; } });
  const expires = input({ name: 'expires_at', type: 'datetime-local', title: '留空则长期有效' });
  const allModels = input({ type: 'checkbox', class: '', checked: true });
  const modelList = h('div', { class: 'checkbox-list', hidden: true });
  let modelLoadError = '';
  allModels.addEventListener('change', () => { modelList.hidden = allModels.checked; });
  const error = h('p', { class: 'form-error', role: 'alert' });
  const submit = button('创建', { type: 'submit', kind: 'primary' });
  const form = h('form', { class: 'dialog-body form-stack', onsubmit: async (event) => {
    event.preventDefault(); error.textContent = '';
    if(personaLoadError){error.textContent=personaLoadError;return;}
    if(persona.disabled){error.textContent='正在加载角色，请稍候再创建。';return;}
    const selected = [...modelList.querySelectorAll('input:checked')].map((element) => element.value);
    if (!allModels.checked && modelLoadError) { error.textContent = modelLoadError; return; }
    if (!allModels.checked && !selected.length) { error.textContent = '请至少选择一个模型。'; return; }
    if (expires.value && new Date(expires.value) <= new Date()) { error.textContent = '有效期必须晚于当前时间。'; return; }
    submit.disabled = true;
    try {
      const data = await api('/api/keys', { method: 'POST', body: { name: name.value.trim(), persona_id:persona.value||null, quota: accountQuota.checked ? null : Number(quota.value), models: allModels.checked ? [] : selected, expires_at: expires.value ? new Date(expires.value).toISOString() : null } });
      const secret = data.key || data.secret;
      if (!secret || typeof secret !== 'string') throw new Error('Key 已创建，但平台没有返回可显示的密钥。请刷新列表核对。');
      sheet.close(); refresh();
      const display = h('div', { class: 'key-reveal' }, secret);
      let reveal;
      reveal = dialog('API Key 已创建', h('div', { class: 'dialog-body' }, h('p', { class: 'dialog-message' }, '请立即保存。关闭后无法再次查看完整密钥。'), display, h('div', { class: 'dialog-actions' }, button('关闭', { onclick: () => reveal.close() }), button('复制密钥', { kind: 'primary', icon: 'copy', onclick: () => copy(display.textContent) }))), { onClose: () => { display.textContent = ''; } });
    } catch (failure) { error.textContent = failure.message; refresh(); }
    finally { submit.disabled = false; }
  } }, field('名称', name), h('details', { class: 'advanced' }, h('summary', { title: '设置独立额度、模型范围和有效期' }, '高级设置'), h('div', { class: 'form-stack' }, field('额度（Credits）', quota, '限制此 Key 可使用的 Credits'), h('label', { class: 'checkbox-row', title: '不设置独立上限，仍受账户余额限制' }, accountQuota, '使用账户可用额度'), field('到期时间（可选）', expires), h('div', { class: 'field' }, h('label', {}, '模型范围'), h('label', { class: 'checkbox-row', title: '此 Key 仍只可访问账户被授权的模型' }, allModels, '账户允许的全部模型'), modelList))), error, h('div', { class: 'dialog-actions', style: { marginTop: '4px' } }, button('取消', { onclick: () => sheet.close() }), submit));
  form.insertBefore(field('预加载角色（可选）',persona,'每次聊天 API 调用自动注入此角色的 JSON 设定'),form.children[1]);
  form.insertBefore(h('p',{class:'muted',style:{fontSize:'11px'}},'绑定后，应用照常发送 messages 即可；角色设定在聊天请求中自动加载。'),form.children[2]);
  const sheet = dialog('创建 API Key', form);
  api('/api/personas',{signal:ctx.signal}).then(data=>{if(!sheet.element.isConnected)return;fillPersonaSelect(persona,items(data));persona.disabled=false;}).catch(failure=>{if(failure.name!=='AbortError'){personaLoadError=failure.message;error.textContent=failure.message;}});
  sheet.element.classList.add('compact');
  api('/api/models', { signal: ctx.signal }).then((data) => {
    if (!sheet.element.isConnected) return;
    const models = items(data);
    modelList.replaceChildren(...models.map((model) => h('label', { class: 'checkbox-row' }, input({ type: 'checkbox', class: '', value: model.model_id || model.id }), h('span', { class: 'mono' }, model.model_id || model.id))));
    if (!models.length) modelList.append(h('span', { class: 'muted' }, '暂无可选模型'));
  }).catch((failure) => { modelLoadError = failure.message; modelList.replaceChildren(errorBox(failure.message)); });
}

const typeNames = { text: '语言模型', llm: '语言模型', chat: '语言模型', image: '图像', speech: '语音', audio: '语音', tts: '语音合成', asr: '语音识别', music: '音乐', video: '视频' };
export function modelType(value) { return typeNames[value] || value || '—'; }

const modelReasons = {
  busy_probe_unavailable: '暂时无法确认模型的占用情况',
  owner_must_load_model: '请先在本机工作台加载此模型',
  backend_offline: '推理服务离线',
  'backend-offline': '推理服务离线',
  model_not_loaded: '模型尚未加载',
  owner_disabled: '管理员尚未开放此模型',
  disabled: '管理员尚未开放此模型',
  unsupported: '此模型尚未接入',
};
export function modelStatusMessage(model) {
  if (modelReasons[model.reason]) return modelReasons[model.reason];
  const value = model.message || model.reason;
  return typeof value === 'string' ? modelReasons[value] || value : '';
}
export function modelCapabilities(model) {
  const capabilities = Array.isArray(model.capabilities) ? model.capabilities : [];
  const high = model.thinking === 'high' || model.thinking_default === 'high';
  return [...new Set([...(high ? ['默认高思考'] : []), ...capabilities.filter((item) => !high || item !== 'thinking').map((item) => ({ thinking: '思考', vision: '视觉', tools: '工具调用', streaming: '流式输出' })[item] || item)])];
}

export function modelsPage(ctx) {
  const view = resource(ctx, async () => {
    const [data, media] = await Promise.allSettled(['/api/models', '/api/chat/providers']
      .map((path) => api(path, { signal: ctx.signal })));
    if (data.status === 'rejected') throw data.reason;
    return { language: items(data.value), media: media.status === 'fulfilled' ? items(media.value) : [] };
  }, (data) => h('div', {}, panel('语言模型', table([
    { label: '模型', render: (row) => h('div', {}, h('span', { class: 'mono' }, row.model_id || row.id), (row.name || row.title) && h('div', { class: 'cell-secondary' }, row.name || row.title)) },
    { label: '类型', render: (row) => modelType(row.type || row.kind || 'text') },
    { label: '状态', render: (row) => h('div', {}, status(row.status || row.state), modelStatusMessage(row) && h('div', { class: 'cell-secondary', dataset: { reasonCode: row.reason || '' } }, modelStatusMessage(row))) },
    { label: '上下文', render: (row) => row.context_window ? `${number(row.context_window, 0)} Tokens` : '—' },
    { label: 'Credits / 百万 Tokens', render: (row) => row.pricing ?
      `输入 ${number(row.pricing.input_credits_per_million)} / 输出 ${number(row.pricing.output_credits_per_million)}` : '—' },
    { label: '能力', render: (row) => h('div', { class: 'tag-list' }, modelCapabilities(row).map((capability) => h('span', { class: 'tag' }, capability))) },
  ], data.language, { empty: '暂无已授权的模型' })), panel('聊天媒体服务', table([
    { label: '模型 / 工作流', render: (row) => h('div', {}, row.name, h('div', { class: 'cell-secondary mono' }, row.model_id)) },
    { label: '类型', render: (row) => modelType(row.type) },
    { label: '状态', render: (row) => status(row.status) },
    { label: '计费', render: (row) => `${number(row.pricing.credits_per_unit, 6)} Credits / ${({image: '张', second: '秒', task: '次'})[row.pricing.unit] || row.pricing.unit}` },
  ], data.media.filter((provider) => provider.available).flatMap((provider) => provider.workflows
    .filter((workflow) => workflow.pricing?.configured)
    .map((workflow) => ({ ...workflow, name: provider.name, type: provider.type, status: provider.status }))),
  { empty: '暂无已开放的媒体工作流' }))));
  const timer = window.setInterval(() => { if (!document.hidden) view.refresh({ quiet: true }); }, 8000);
  ctx.signal.addEventListener('abort', () => window.clearInterval(timer), { once: true });
  return h('div', {}, pageHeader('可用模型', null, iconButton('refresh', '刷新模型状态', { onclick: () => view.refresh() })), view.root);
}

export function detailDialog(title, data) { return dialog(title, h('div', { class: 'dialog-body' }, jsonView(data)), { wide: true }); }
