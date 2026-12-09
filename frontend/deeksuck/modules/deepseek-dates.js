/* Static behavior: DeepSeek module 59754 ck/cj/dC/dl, public-asset evidence only. */
export const DATE_PRESETS = Object.freeze([
  ['today', '今天'], ['yesterday', '昨天'], ['last7Days', '近 7 天'], ['last30Days', '近 30 天'], ['thisMonth', '本月'], ['lastMonth', '上月'],
]);
export const FIRST_SUPPORTED_DATE = '2024-04-26';
const DAY = 86400;
const LABELS = Object.fromEntries(DATE_PRESETS);

export function timezoneSeconds(value = 0, now = new Date()) {
  if (value === 'device' || value === 'local') return -now.getTimezoneOffset() * 60;
  if (value === 'UTC' || value === 'UTC+0' || value === 'GMT') return 0;
  if (typeof value === 'number') {
    if (!Number.isInteger(value) || value % 900 || value < -43200 || value > 50400) throw new RangeError('Invalid timezone offset');
    return value;
  }
  const offset = /^(?:UTC|GMT)([+-])(\d{1,2})(?::(\d{2}))?$/.exec(String(value));
  if (offset) return timezoneSeconds((offset[1] === '-' ? -1 : 1) * (Number(offset[2]) * 3600 + Number(offset[3] ?? 0) * 60), now);
  try {
    const parts = Object.fromEntries(new Intl.DateTimeFormat('en-GB', {timeZone: value, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'}).formatToParts(now).map(part => [part.type, part.value]));
    const shifted = Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day), Number(parts.hour), Number(parts.minute), Number(parts.second)) / 1000;
    return timezoneSeconds(shifted - Math.floor(now.getTime() / 1000), now);
  } catch {throw new RangeError('Invalid timezone');}
}

const dateKey = date => `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, '0')}-${String(date.getUTCDate()).padStart(2, '0')}`;
function civilDate(year, month, day = 1) {return dateKey(new Date(Date.UTC(year, month, day)));}

export function parseDateKey(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(String(value))) throw new RangeError('Expected YYYY-MM-DD');
  const date = new Date(`${value}T00:00:00Z`);
  if (!Number.isFinite(date.getTime()) || dateKey(date) !== value) throw new RangeError('Invalid calendar date');
  return date;
}

export function normalizeDateFilter(value = 'last30Days') {
  if (typeof value === 'string') value = {kind: 'preset', preset: value};
  if (value?.kind === 'preset' && Object.hasOwn(LABELS, value.preset)) return {kind: 'preset', preset: value.preset};
  if (value?.kind === 'custom') {
    let startDate = dateKey(parseDateKey(value.startDate)), endDate = dateKey(parseDateKey(value.endDate));
    if (startDate > endDate) [startDate, endDate] = [endDate, startDate];
    if ((parseDateKey(endDate) - parseDateKey(startDate)) / 86400000 > 30) throw new RangeError('只支持查询最多 31 天的数据');
    return {kind: 'custom', startDate, endDate};
  }
  throw new RangeError('Unknown date preset');
}

export function resolveDateRange(value = 'last30Days', timezone = 0, now = new Date()) {
  const filter = normalizeDateFilter(value), tz = timezoneSeconds(timezone, now);
  const today = new Date(now.getTime() + tz * 1000), year = today.getUTCFullYear(), month = today.getUTCMonth(), day = today.getUTCDate();
  let startDate, endDate = civilDate(year, month, day);
  if (filter.kind === 'custom') ({startDate, endDate} = filter);
  else switch (filter.preset) {
    case 'today': startDate = endDate; break;
    case 'yesterday': startDate = endDate = civilDate(year, month, day - 1); break;
    case 'last7Days': startDate = civilDate(year, month, day - 6); break;
    case 'last30Days': startDate = civilDate(year, month, day - 29); break;
    case 'thisMonth': startDate = civilDate(year, month, 1); break;
    case 'lastMonth': startDate = civilDate(year, month - 1, 1); endDate = civilDate(year, month, 0); break;
  }
  return {...filter, startDate, endDate, startSec: parseDateKey(startDate).getTime() / 1000 - tz, endSec: parseDateKey(endDate).getTime() / 1000 - tz + DAY, timezone: tz};
}

export function calendarDays(year, month, today = '', startDay = 0) {
  const first = new Date(Date.UTC(year, month, 1)), offset = (first.getUTCDay() - startDay + 7) % 7;
  const count = 7 * Math.ceil((offset + new Date(Date.UTC(year, month + 1, 0)).getUTCDate()) / 7);
  return Array.from({length: count}, (_, index) => {
    const date = new Date(Date.UTC(year, month, index - offset + 1)), key = dateKey(date);
    return {key, day: date.getUTCDate(), inMonth: date.getUTCMonth() === month, isToday: key === today};
  });
}

export function dateSelectionState(key, {today, start = null, end = null, minDate = FIRST_SUPPORTED_DATE}) {
  const outside = key < minDate || key > today;
  const tooFar = Boolean(start && !end && Math.abs(parseDateKey(key) - parseDateKey(start)) > 30 * 86400000);
  return {disabled: outside || tooFar, reason: !outside && tooFar ? '只支持查询最多 31 天的数据' : '',
    isStart: key === start, isEnd: Boolean(end && key === end), inRange: Boolean(start && end && key > start && key < end)};
}

function ensureStyles() {
  if (document.querySelector('link[data-deeksuck-controls]')) return;
  const link = document.createElement('link'); link.rel = 'stylesheet'; link.href = new URL('../deepseek-controls.css', import.meta.url).href;
  link.dataset.deeksuckControls = ''; document.head.append(link);
}

const chevron = direction => `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="${direction === 'prev' ? 'M10.26 3.2a.75.75 0 0 1 .04 1.06L6.773 8l3.527 3.74a.75.75 0 1 1-1.1 1.02l-4-4.25a.75.75 0 0 1 0-1.02l4-4.25a.75.75 0 0 1 1.06-.04z' : 'M5.74 3.2a.75.75 0 0 0-.04 1.06L9.227 8 5.7 11.74a.75.75 0 1 0 1.1 1.02l4-4.25a.75.75 0 0 0 0-1.02l-4-4.25a.75.75 0 0 0-1.06-.04z'}"/></svg>`;
const check = '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="m3.25 8 3.1 3.1 6.4-6.4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>';

export function mountDateFilter(trigger, {onChange, initial = 'last30Days', timezone = 0, minDate = FIRST_SUPPORTED_DATE} = {}) {
  if (!trigger || typeof trigger.replaceChildren !== 'function') throw new TypeError('A date trigger element is required');
  parseDateKey(minDate);
  ensureStyles();
  let value = normalizeDateFilter(initial), zone = timezoneSeconds(timezone), open = false, custom = false, animated = true, destroyed = false;
  let mobile = window.innerWidth <= 768, start = null, end = null, rightMonth, focusDate;
  const original = {html: trigger.innerHTML, role: trigger.getAttribute('role'), tabIndex: trigger.getAttribute('tabindex'), expanded: trigger.getAttribute('aria-expanded')};
  trigger.classList.add('ds-ref-controls', 'ds-ref-date-trigger');
  if (trigger.tagName !== 'BUTTON') {trigger.setAttribute('role', 'button'); trigger.tabIndex = 0;}
  trigger.setAttribute('aria-haspopup', 'dialog'); trigger.setAttribute('aria-expanded', 'false');
  const popup = document.createElement('div'); popup.className = 'ds-ref-controls ds-ref-date-popup'; popup.hidden = true;
  popup.setAttribute('role', 'dialog'); popup.setAttribute('aria-label', '日期筛选');
  document.body.append(popup);
  const presets = document.createElement('div'), presetList = document.createElement('div');
  presets.className = 'ds-ref-date-presets'; presetList.className = 'ds-ref-date-preset-list'; presets.append(presetList); popup.append(presets);
  let customRoot = null, calendarStrip = null;
  const today = () => resolveDateRange('today', zone).startDate;
  const monthFor = key => {const date = parseDateKey(key); return Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), 1);};
  rightMonth = monthFor(today());
  const monthShift = (timestamp, amount) => {const date = new Date(timestamp); return Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + amount, 1);};

  function updateTrigger() {
    const label = value.kind === 'preset' ? LABELS[value.preset] : `${value.startDate.slice(5).replace('-', '/')} - ${value.endDate.slice(5).replace('-', '/')}`;
    if (!trigger.querySelector('.ds-ref-date-trigger-value')) trigger.innerHTML = '<span class="ds-ref-date-trigger-label">日期</span><span class="ds-ref-date-trigger-divider"></span><span class="ds-ref-date-trigger-value"></span><span class="ds-ref-date-trigger-chevron"><svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg></span>';
    trigger.querySelector('.ds-ref-date-trigger-value').textContent = label;
    trigger.classList.toggle('ds-ref-date-trigger--open', open);
    trigger.setAttribute('aria-expanded', String(open));
  }

  function position() {
    if (!open || destroyed) return;
    const anchor = trigger.getBoundingClientRect(), bounds = popup.getBoundingClientRect();
    const x = Math.min(Math.max(anchor.left, 8), Math.max(8, window.innerWidth - bounds.width - 8));
    const below = anchor.bottom + 8;
    const y = below + bounds.height <= window.innerHeight - 8 || anchor.top < bounds.height + 16 ? below : anchor.top - bounds.height - 8;
    popup.style.left = `${x}px`; popup.style.top = `${Math.max(8, y)}px`;
  }

  function alignMonths(from, to) {
    if (mobile) {rightMonth = monthFor(from ?? to ?? today()); return;}
    const shown = new Set([rightMonth, monthShift(rightMonth, -1)]);
    if ((from && shown.has(monthFor(from))) || (to && shown.has(monthFor(to)))) return;
    rightMonth = monthFor(to ?? from ?? today());
  }

  function close(restoreFocus = false) {
    open = false; custom = false; animated = true; popup.hidden = true; updateTrigger();
    if (restoreFocus) trigger.focus({preventScroll: true});
  }

  function apply(next) {
    value = normalizeDateFilter(next); updateTrigger();
    onChange?.(resolveDateRange(value, zone));
    close(true);
  }

  function chooseDate(key) {
    const state = dateSelectionState(key, {today: today(), start, end, minDate});
    if (state.disabled) return;
    if (start && end) {start = key; end = null; focusDate = key; render(); return;}
    if (!start) {start = key; focusDate = key; render(); return;}
    end = key;
    if (end < start) [start, end] = [end, start];
    apply({kind: 'custom', startDate: start, endDate: end});
  }

  function navButton(direction, timestamp, enabled) {
    if (!enabled) {const space = document.createElement('span'); space.className = 'ds-ref-calendar-nav-space'; return space;}
    const button = document.createElement('button'); button.type = 'button'; button.className = 'ds-ref-calendar-nav';
    button.setAttribute('aria-label', direction === 'prev' ? '上个月' : '下个月'); button.innerHTML = chevron(direction);
    const firstMonth = monthFor(minDate), lastMonth = monthFor(today());
    button.disabled = direction === 'prev' ? (mobile ? rightMonth : monthShift(rightMonth, -1)) <= firstMonth : rightMonth >= lastMonth;
    button.addEventListener('click', () => {rightMonth = monthShift(rightMonth, direction === 'prev' ? -1 : 1); animated = false; render();});
    return button;
  }

  function calendar(timestamp, left) {
    const date = new Date(timestamp), year = date.getUTCFullYear(), month = date.getUTCMonth();
    const panel = document.createElement('div'); panel.className = 'ds-ref-calendar';
    const header = document.createElement('div'); header.className = 'ds-ref-calendar-header';
    const title = document.createElement('span'); title.className = 'ds-ref-calendar-title'; title.textContent = `${year}年${month + 1}月`;
    header.append(navButton('prev', timestamp, mobile || left), title, navButton('next', timestamp, !left));
    const week = document.createElement('div'); week.className = 'ds-ref-calendar-week';
    for (const text of ['日', '一', '二', '三', '四', '五', '六']) {const day = document.createElement('span'); day.textContent = text; week.append(day);}
    const grid = document.createElement('div'); grid.className = 'ds-ref-calendar-days'; grid.setAttribute('role', 'grid');
    const days = calendarDays(year, month, today());
    for (const item of days) {
      if (!item.inMonth) {const space = document.createElement('span'); space.className = 'ds-ref-calendar-date ds-ref-calendar-date--outside'; grid.append(space); continue;}
      const state = dateSelectionState(item.key, {today: today(), start, end, minDate});
      const cell = document.createElement('button'); cell.type = 'button'; cell.className = 'ds-ref-calendar-date';
      cell.dataset.date = item.key; cell.setAttribute('role', 'gridcell'); cell.setAttribute('aria-label', item.key); cell.setAttribute('aria-selected', String(state.isStart || state.isEnd));
      cell.disabled = state.disabled; cell.title = state.reason;
      cell.classList.toggle('ds-ref-calendar-date--start', state.isStart); cell.classList.toggle('ds-ref-calendar-date--end', state.isEnd); cell.classList.toggle('ds-ref-calendar-date--range', state.inRange);
      if (start && end && end !== start && item.key >= start && item.key < end) cell.classList.add('ds-ref-calendar-date--bridge-right');
      if (start && end && end !== start && item.key > start && item.key <= end) cell.classList.add('ds-ref-calendar-date--bridge-left');
      cell.innerHTML = `<span class="ds-ref-calendar-date-inner">${item.day}${item.isToday ? '<i class="ds-ref-calendar-today"></i>' : ''}</span>`;
      cell.tabIndex = (focusDate ?? start ?? today()) === item.key ? 0 : -1;
      cell.addEventListener('click', () => chooseDate(item.key));
      cell.addEventListener('keydown', event => {
        const shifts = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7};
        if (event.key === 'Enter' || event.key === ' ') {event.preventDefault(); chooseDate(item.key); return;}
        if (!Object.hasOwn(shifts, event.key)) return;
        event.preventDefault(); const next = new Date(parseDateKey(item.key).getTime() + shifts[event.key] * 86400000), key = dateKey(next);
        if (dateSelectionState(key, {today: today(), start, end, minDate}).disabled) return;
        focusDate = key;
        if (!popup.querySelector(`[data-date="${key}"]`)) rightMonth = monthFor(key);
        animated = false; render(); popup.querySelector(`[data-date="${key}"]`)?.focus();
      });
      grid.append(cell);
    }
    panel.append(header, week, grid);
    return panel;
  }

  function beginCustom() {
    if (custom) return;
    const range = resolveDateRange(value, zone); start = range.startDate; end = range.endDate; alignMonths(start, end);
    custom = true; animated = true; render();
  }

  function render() {
    popup.classList.toggle('ds-ref-date-popup--mobile', mobile);
    popup.classList.toggle('ds-ref-date-popup--custom', custom);
    popup.classList.toggle('ds-ref-date-popup--animate', animated);
    const rows = [];
    for (const [preset, label] of [...DATE_PRESETS, ['custom', '自定义']]) {
      const selected = preset === 'custom' ? value.kind === 'custom' : value.kind === 'preset' && value.preset === preset;
      const row = document.createElement('button'); row.type = 'button'; row.className = 'ds-ref-date-preset';
      row.classList.toggle('ds-ref-date-preset--custom-active', preset === 'custom' && custom);
      const text = document.createElement('span'); text.textContent = label;
      const mark = document.createElement('span'); mark.className = 'ds-ref-date-preset-check'; if (selected) mark.innerHTML = check;
      row.append(text, mark); row.addEventListener('click', () => preset === 'custom' ? beginCustom() : apply({kind: 'preset', preset})); rows.push(row);
    }
    presetList.replaceChildren(...rows);
    if (custom) {
      if (!customRoot) {customRoot = document.createElement('div'); customRoot.className = 'ds-ref-date-custom'; calendarStrip = document.createElement('div'); calendarStrip.className = 'ds-ref-date-calendar-strip'; customRoot.append(calendarStrip); popup.append(customRoot);}
      const panels = mobile ? [] : [calendar(monthShift(rightMonth, -1), true)]; panels.push(calendar(rightMonth, false)); calendarStrip.replaceChildren(...panels);
    } else {customRoot?.remove(); customRoot = null; calendarStrip = null;}
    updateTrigger(); requestAnimationFrame(position);
  }

  function show() {
    if (open) return close();
    mobile = window.innerWidth <= 768; open = true; focusDate = null; animated = true;
    if (value.kind === 'custom') {start = value.startDate; end = value.endDate; alignMonths(start, end); custom = !mobile; animated = false;}
    else custom = false;
    popup.hidden = false; render(); position();
  }
  function keyboard(event) {if (event.key === 'Enter' || event.key === ' ') {event.preventDefault(); show();} else if (event.key === 'ArrowDown') {event.preventDefault(); if (!open) show(); popup.querySelector('button:not(:disabled)')?.focus();}}
  const outside = event => {if (open && !trigger.contains(event.target) && !popup.contains(event.target)) close();};
  const escape = event => {if (open && event.key === 'Escape') {event.preventDefault(); close(true);}};
  const resize = () => {mobile = window.innerWidth <= 768; close();};
  trigger.addEventListener('click', show); trigger.addEventListener('keydown', keyboard);
  document.addEventListener('pointerdown', outside); document.addEventListener('keydown', escape);
  window.addEventListener('resize', resize); window.addEventListener('scroll', position, true);
  const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(position) : null; observer?.observe(popup);
  updateTrigger();
  return {getValue: () => resolveDateRange(value, zone), setValue(next) {value = normalizeDateFilter(next); if (open) close(); updateTrigger();},
    setTimezone(next) {zone = timezoneSeconds(next); rightMonth = monthFor(today()); close(); updateTrigger();},
    destroy() {if (destroyed) return; destroyed = true; observer?.disconnect(); trigger.removeEventListener('click', show); trigger.removeEventListener('keydown', keyboard);
      document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', escape); window.removeEventListener('resize', resize); window.removeEventListener('scroll', position, true);
      popup.remove(); trigger.innerHTML = original.html; trigger.classList.remove('ds-ref-controls', 'ds-ref-date-trigger', 'ds-ref-date-trigger--open'); trigger.removeAttribute('aria-haspopup');
      for (const [attribute, previous] of [['role', original.role], ['tabindex', original.tabIndex], ['aria-expanded', original.expanded]]) previous === null ? trigger.removeAttribute(attribute) : trigger.setAttribute(attribute, previous);}};
}
