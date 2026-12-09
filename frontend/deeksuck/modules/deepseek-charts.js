/* Static reconstruction seeds: reference/deepseek/analysis.json, module 59754 dS/dj/dU/dW.
 * Local Apache ECharts 5.4.3 only. No account data, telemetry or network data fetches. */
const FONT = '"Inter", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
const NICE = [1, 1.2, 1.4, 1.6, 1.8, 2, 2.2, 2.5, 3, 3.5, 4, 4.5, 5, 6, 7, 8, 9, 10];
const MODEL_COLORS = ['#FD8D3C', '#FED976', '#FC4E2A', '#FEB24C', '#E31A1C', '#FFFFB2', '#B10026'];
const KEY_COLORS = ['#3B82F6','#3C65DF','#6937E6','#3FB8E2','#4254D0','#373FE6','#36A3DA','#3F82E2','#366DDA','#3736DA','#6042D0','#503ECD','#3E5BCD','#4A3CDF','#44B1CD','#3F4BE2','#3C9CDF','#4283D0','#6E36DA','#3E8BCD','#803CDF','#C139DD','#8F42D0','#8A39DD','#BF42D0','#A437E6','#A436DA','#803ECD','#B73CDF','#DE37E6','#DA36D9','#DF3CD1','#D2419C','#D042B2','#DD39C2','#DD398B','#DF3C9B','#D04282','#E637B3','#DA36A2','#DF3C64','#DD5539','#E63778','#D2416C','#DD3955','#E6373E','#DF4B3C','#D04253','#E23F4D','#D24741','#C49D3D','#E0A136','#E66B37','#D7963C','#DA7E3B','#E2673F','#D58637','#D0AB38','#CE7540','#D06142','#A4B33C','#BDA139','#B5BA3C','#CBB235','#D6D033','#8BB34B','#CDC139','#A3CC42','#A3C345','#AAC03B','#6FBE46','#81BC47','#5AC850','#7FC34E','#61B44B','#48C047','#6DB84F','#7BCF4A','#83B34B','#5DC34A','#4FB954','#4BB458','#47C06F','#50C86E','#4BB47B','#50B665','#4AC388','#4AC35F','#4FB978','#50B687','#50C897','#4FB99B','#42B5C6','#4BB49E','#4DCDC3','#47C098','#49C0C6','#41CBCB','#44C9D5','#4FB9AB'];
const TOKEN_COLORS = ['#0C70F3', '#60B3FE', '#A0DCFD'];
let chartLibraryPromise;

export function niceYAxis(maximum, integerOnly = false) {
  if (!(maximum > 0)) return {max: 2, interval: 2, ticks: [2]};
  const target = maximum / 1.7;
  let exponent = Math.floor(Math.log(target) / Math.LN10);
  if (target / 10 ** exponent >= 10) exponent++;
  const magnitude = 10 ** exponent;
  const normalized = Number((target / magnitude).toPrecision(12));
  const nice = NICE.find(value => value >= normalized) ?? 10;
  const precision = Math.min(Math.max(-exponent + 2, 0), 20);
  let interval = Number((nice * magnitude).toFixed(precision));
  if (integerOnly) interval = Math.ceil(interval);
  const ticks = [1, 2].map(multiplier => Number((multiplier * interval).toFixed(precision)));
  return {max: ticks[1], interval, ticks};
}

export function tickIndices(length) {
  const result = new Set();
  if (length <= 0) return result;
  const count = length <= 3 ? length : length <= 7 ? 3 : 4;
  if (count === 1) return result.add(0);
  for (let index = 0; index < count; index++) result.add(Math.round(index * (length - 1) / (count - 1)));
  return result;
}

function truncatedRatio(value, exponent) {
  const [mantissa, scientific = '0'] = Math.abs(value).toString().toLowerCase().split('e');
  const [whole, fraction = ''] = mantissa.split('.');
  const integer = BigInt(whole + fraction);
  const power = Number(scientific) - fraction.length + 2 - exponent;
  const scaled = power >= 0 ? integer * 10n ** BigInt(power) : integer / 10n ** BigInt(-power);
  const digits = scaled.toString().padStart(3, '0');
  const text = `${digits.slice(0, -2)}.${digits.slice(-2)}`.replace(/\.?0+$/, '');
  return (value < 0 ? '-' : '') + text;
}

export function compactNumber(value) {
  const absolute = Math.abs(value);
  if (absolute >= 1e9) return truncatedRatio(value, 9) + 'B';
  if (absolute >= 1e6) return truncatedRatio(value, 6) + 'M';
  if (absolute >= 1e3) return truncatedRatio(value, 3) + 'K';
  return Number(value).toLocaleString('en-US');
}

export function yLabelWidth(ticks, formatter = compactNumber, minimum = 0) {
  const count = Math.max(...ticks.map(value => formatter(value).length));
  return Math.max(22 + (count < 3 ? 0 : (count - 2) * 7.5), minimum);
}

export function stackSegments(values, colors) {
  const positive = values.map((value, index) => ({value, color: colors[index]})).filter(item => item.value > 0).reverse();
  const total = positive.reduce((sum, item) => sum + item.value, 0);
  if (total <= 0) return {total: 0, segments: []};
  let cursor = 0;
  return {total, segments: positive.map(item => ({start: cursor, end: cursor += item.value / total, color: item.color}))};
}

function mergeSmallSegments(segments) {
  const result = [];
  for (const item of segments) {
    const last = result[result.length - 1];
    if (item.end - item.start < .01) {
      if (last) last.end = item.end;
      else result.push({...item});
    } else if (last && last.end - last.start < .01) result[result.length - 1] = {start: last.start, end: item.end, color: item.color};
    else result.push({...item});
  }
  return result;
}

export function gradientStops(segments, boundaries) {
  if (!boundaries) return segments.flatMap(item => [{offset: item.start, color: item.color}, {offset: item.end, color: item.color}]);
  const result = [];
  for (let index = 0; index < boundaries.length - 1; index++) {
    const middle = (boundaries[index] + boundaries[index + 1]) / 2;
    const color = segments.find(item => middle >= item.start && middle <= item.end)?.color ?? segments.at(-1)?.color ?? 'rgba(0,0,0,0)';
    result.push({offset: boundaries[index], color}, {offset: boundaries[index + 1], color});
  }
  return result;
}

export function commonBoundaries(oldSegments, nextSegments) {
  const sorted = [...oldSegments, ...nextSegments].flatMap(item => [item.start, item.end]).concat(0, 1).sort((a, b) => a - b);
  const result = [];
  for (const value of sorted) if (!result.length || value - result.at(-1) > 1e-6) result.push(value);
  return result;
}

export function roundedBarShape({centerX, baseline, top, bandWidth, radius = 2, minimumHeight = 4}) {
  const width = Math.min(120, Math.max(4, .72 * bandWidth));
  const height = Math.max(baseline - top, minimumHeight);
  return {x: centerX - width / 2, y: baseline - height, width, height, r: [radius, radius, 0, 0]};
}

const finite = value => value !== null && value !== undefined && Number.isFinite(Number(value));
const number = value => finite(value) ? Number(value) : 0;
const escapeHTML = value => String(value).replace(/[&<>"']/g, character => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[character]));
const fullNumber = value => Number(value).toLocaleString('en-US', {maximumFractionDigits: 6});

export function usageCategory(value, bucket = 'day', timezone = 0) {
  const text = String(value);
  if (/^\d{4}-\d{2}-\d{2}$/.test(text) || /^\d{2}:\d{2}$/.test(text)) return text;
  const numeric = typeof value === 'number' || /^\d{10}(?:\d{3})?$/.test(text);
  const stamp = numeric ? Number(value) * (Math.abs(Number(value)) < 1e12 ? 1000 : 1) : Date.parse(text);
  if (!Number.isFinite(stamp)) return text;
  const offset = Number(timezone);
  const shifted = new Date(stamp + (Number.isFinite(offset) ? offset : 0) * 1000);
  if (!Number.isFinite(shifted.getTime())) return text;
  const iso = shifted.toISOString();
  const bucketSeconds = Number(bucket);
  return ['hour', 'hourly', '1h'].includes(bucket) || bucketSeconds > 0 && bucketSeconds < 86400 ? iso.slice(11, 16) : iso.slice(0, 10);
}

export function normalizeUsageRows(data) {
  const rows = Array.isArray(data) ? data : data?.series;
  if (!Array.isArray(rows)) return [];
  return rows.map(row => Array.isArray(row) ? {date: row[0], credits: row[1], requests: row[2], input_tokens: row[3], output_tokens: row[4], total_tokens: row[5], groups: row[6]} : row)
    .filter(row => row && typeof row === 'object' && row.date !== null && row.date !== undefined)
    .map(row => ({...row, date: usageCategory(row.date, data?.bucket, data?.timezone)}));
}

function groupsForRow(row, mode) {
  let value = row.groups;
  const modeKey = mode === 'apiKey' && value?.key ? 'key' : mode;
  if (value && !Array.isArray(value) && value[modeKey] && typeof value[modeKey] === 'object') value = value[modeKey];
  if (Array.isArray(value)) return value.filter(group => !group.groupBy || group.groupBy === mode || mode === 'apiKey' && group.groupBy === 'key').map(group => ({key: String(group.key ?? group.id ?? group.label ?? group.name ?? ''), label: String(group.label ?? group.name ?? group.key ?? ''), value: number(group.value ?? group.credits ?? group.cost)}));
  if (value && typeof value === 'object') return Object.entries(value).filter(([, amount]) => finite(amount) || (amount && typeof amount === 'object')).map(([key, amount]) => ({key, label: String(amount?.label ?? key), value: number(amount?.value ?? amount?.credits ?? amount)}));
  return [];
}

export function costSeries(rows, groupBy = 'model', label = '消费金额') {
  const map = new Map();
  rows.forEach((row, index) => {
    const groups = groupsForRow(row, groupBy);
    for (const item of groups.length ? groups : [{key: '__ungrouped__', label, value: number(row.credits)}]) {
      if (!map.has(item.key)) map.set(item.key, {key: item.key, label: item.label, values: rows.map(() => 0), total: 0});
      const group = map.get(item.key);
      group.values[index] += item.value;
      group.total += item.value;
    }
  });
  return [...map.values()].sort((left, right) => right.total > left.total ? 1 : -1);
}

function tokenSeries(rows) {
  const hasOutput = rows.some(row => finite(row.output_tokens));
  const hasInput = rows.some(row => finite(row.input_tokens));
  const splitCache = rows.length > 0 && rows.every(row => finite(row.input_tokens) && finite(row.cached_input_tokens ?? row.prompt_cache_hit_tokens) && number(row.cached_input_tokens ?? row.prompt_cache_hit_tokens) <= number(row.input_tokens));
  const result = [];
  if (hasOutput) result.push({label: '输出', values: rows.map(row => number(row.output_tokens))});
  if (hasInput) result.push({label: splitCache ? '输入（未命中缓存）' : '输入', values: rows.map(row => number(row.input_tokens) - (splitCache ? number(row.cached_input_tokens ?? row.prompt_cache_hit_tokens) : 0))});
  if (splitCache) result.push({label: '输入（命中缓存）', values: rows.map(row => number(row.cached_input_tokens ?? row.prompt_cache_hit_tokens))});
  if (!result.length && rows.some(row => finite(row.total_tokens))) result.push({label: 'Tokens', values: rows.map(row => number(row.total_tokens))});
  return result;
}

function xLabel(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  return match ? `${Number(match[2])}/${Number(match[3])}` : value;
}

function tooltipDate(value) {
  const match = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(value);
  if (!match) return value;
  const next = `${String(Number(match[1]) + 1).padStart(2, '0')}:${match[2]}`;
  return `${value}～${next}`;
}

function theme() {
  const dark = document.body.hasAttribute('data-ds-dark-theme') || matchMedia('(prefers-color-scheme: dark)').matches;
  return {text: dark ? 'rgb(150,150,150)' : 'rgba(2,14,54,.6)', grid: dark ? 'rgba(255,255,255,.12)' : '#D2D8E5'};
}

function tooltipPosition(point, parameters, _dom, _rect, sizes, chart, axis, isBar) {
  const index = Array.isArray(parameters) ? parameters[0]?.dataIndex : undefined;
  const center = index !== undefined ? chart.convertToPixel({xAxisIndex: 0}, index) : point[0];
  const categoryWidth = (sizes.viewSize[0] - axis.labelWidth - 12) / Math.max(1, axis.categories);
  const halfBar = isBar ? Math.min(120, Math.max(4, categoryWidth * .72)) / 2 : 12;
  const width = Math.min(sizes.contentSize[0], sizes.viewSize[0] - 16);
  const height = Math.min(sizes.contentSize[1], sizes.viewSize[1] - 16);
  let x = center + halfBar;
  if (x + width + 8 > sizes.viewSize[0]) x = center - width - halfBar;
  x = Math.min(Math.max(x, 8), Math.max(8, sizes.viewSize[0] - width - 8));
  return [x, Math.max(Math.min((sizes.viewSize[1] - height) / 2, sizes.viewSize[1] - 24 - 16 - height), 0)];
}

function tooltipDOM(title, series, values, colors, {cost = false, currency = 'Credits'} = {}) {
  const box = document.createElement('div');
  box.className = `ds-ref-tooltip-content${cost ? ' ds-ref-tooltip-content--cost' : ''}`;
  const total = values.reduce((sum, value) => sum + value, 0);
  if (!cost && colors) {
    box.classList.add('ds-ref-tooltip-token');
    const labels = document.createElement('div'), numbers = document.createElement('div');
    labels.className = 'ds-ref-tooltip-token-column'; numbers.className = 'ds-ref-tooltip-token-column ds-ref-tooltip-token-column--values';
    labels.innerHTML = `<div class="ds-ref-tooltip-heading">${escapeHTML(tooltipDate(title))}</div>`;
    numbers.innerHTML = `<div class="ds-ref-tooltip-heading">${escapeHTML(fullNumber(total))}</div>`;
    for (let index = series.length - 1; index >= 0; index--) {
      const label = document.createElement('div'), amount = document.createElement('div');
      label.className = 'ds-ref-tooltip-token-label'; amount.className = 'ds-ref-tooltip-token-value';
      label.innerHTML = `<i style="background:${escapeHTML(colors[index])}"></i>${escapeHTML(series[index].label)}`;
      amount.textContent = fullNumber(values[index]); labels.append(label); numbers.append(amount);
    }
    box.append(labels, numbers); return box;
  }
  box.innerHTML = `<div class="ds-ref-tooltip-heading"><span>${escapeHTML(tooltipDate(title))}</span>${cost ? `<span>${escapeHTML(fullNumber(total))} ${escapeHTML(currency)}</span>` : ''}</div>`;
  const list = document.createElement('div');
  list.className = 'ds-ref-tooltip-list';
  for (let index = series.length - 1; index >= 0; index--) {
    if (cost && values[index] === 0) continue;
    const row = document.createElement('div');
    row.className = 'ds-ref-tooltip-row';
    row.innerHTML = `<span class="ds-ref-tooltip-label">${colors ? `<i style="background:${escapeHTML(colors[index])}"></i>` : ''}<span>${escapeHTML(series[index].label)}</span></span><span>${escapeHTML(fullNumber(values[index]))}</span>`;
    list.append(row);
  }
  box.append(list);
  if (!cost && series.length > 1) {
    const sum = document.createElement('div');
    sum.className = 'ds-ref-tooltip-total';
    sum.textContent = fullNumber(total);
    box.querySelector('.ds-ref-tooltip-heading').append(sum);
  }
  return box;
}

const tooltipCSS = 'box-sizing:border-box;padding:12px 24px;min-width:200px;background-color:var(--ds-ref-layer);border:1px solid var(--ds-ref-border-inverted);border-radius:24px;box-shadow:var(--ds-ref-shadow);font-family:' + FONT + ';';

function baseAxes(x, axis, colors, formatter = compactNumber) {
  const ticks = tickIndices(x.length);
  return {grid: {left: axis.labelWidth, right: 12, top: 8, bottom: 24},
    xAxis: {type: 'category', data: x, axisTick: {show: false}, axisLabel: {color: colors.text, fontFamily: FONT, interval: index => ticks.has(index), formatter: xLabel}, axisLine: {lineStyle: {color: colors.grid}}},
    yAxis: {type: 'value', min: 0, max: axis.max, interval: axis.interval, splitLine: {lineStyle: {color: colors.grid}}, axisLabel: {color: colors.text, fontFamily: FONT, margin: axis.labelWidth, ...(formatter ? {formatter} : {}), align: 'left'}}};
}

function makeBarRenderer(chart, state, x, series, colors, {radius, cost, currency}) {
  const columns = x.map((_, index) => stackSegments(series.map(item => item.values[index]), colors));
  const axisValues = niceYAxis(Math.max(0, ...columns.map(item => item.total)));
  const axis = {...axisValues, labelWidth: yLabelWidth(axisValues.ticks, compactNumber, cost ? 40 : 0), categories: x.length};
  const colorsNow = theme();
  const fingerprint = JSON.stringify([x, series, colors, radius, colorsNow]);
  if (state.fingerprint === fingerprint) return;
  state.fingerprint = fingerprint;
  const sameX = state.x === JSON.stringify(x);
  const previous = state.columns;
  const oldAxis = state.axis;
  state.x = JSON.stringify(x);
  state.columns = columns;
  state.axis = axis;
  chart.dispatchAction({type: 'hideTip'});
  const option = (duration, stops, totals, currentAxis = axis) => ({animation: Boolean(cost), animationDuration: 0,
    animationDurationUpdate: duration, animationEasingUpdate: 'cubicOut', textStyle: {fontFamily: FONT},
    ...baseAxes(x, currentAxis, colorsNow),
    tooltip: {show: columns.some(item => item.total !== 0), confine: true, enterable: true, transitionDuration: 0, trigger: 'axis',
      formatter: parameters => {const index = parameters[0]?.dataIndex ?? 0; return tooltipDOM(x[index] ?? '', series, series.map(item => item.values[index] ?? 0), colors, {cost, currency});},
      extraCssText: cost ? tooltipCSS.replace('padding:12px 24px', 'padding:0 0 12px') : tooltipCSS,
      position: (point, params, dom, rect, sizes) => tooltipPosition(point, params, dom, rect, sizes, chart, currentAxis, true), axisPointer: {lineStyle: {color: colorsNow.grid}}},
    series: [...series.map((item, index) => ({id: `bar-${index}`, name: item.label, data: item.values, type: 'bar', smooth: true, showSymbol: false,
      itemStyle: {color: colors[index], opacity: 0}, emphasis: {disabled: true}, stack: 'a'})),
      {id: 'roundedBars', type: 'custom', coordinateSystem: 'cartesian2d', encode: {x: 0, y: 3},
        data: x.map((value, index) => [value, index, 0, totals[index] ?? 0]),
        renderItem: (_params, api) => {const index = Number(api.value(1)), total = Number(api.value(3)); if (total <= 0) return {type: 'group', children: []};
          const top = api.coord([api.value(0), total]), bottom = api.coord([api.value(0), 0]), size = api.size?.([1, 0]);
          const shape = roundedBarShape({centerX: top[0], baseline: bottom[1], top: top[1], bandWidth: Array.isArray(size) ? size[0] : size ?? 0, radius});
          return {type: 'rect', shape, transition: ['shape', 'style'], style: {fill: {type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: stops[index] ?? []}}};},
        silent: true, tooltip: {show: false}, z: 2}]});
  if (cost && sameX && previous && previous.length === columns.length) {
    const merged = previous.map(item => mergeSmallSegments(item.segments));
    const boundaries = columns.map((item, index) => commonBoundaries(merged[index], item.segments));
    chart.setOption(option(0, merged.map((segments, index) => gradientStops(segments, boundaries[index])), previous.map(item => item.total), oldAxis ?? axis), {replaceMerge: ['series']});
    chart.setOption(option(300, columns.map((item, index) => gradientStops(item.segments, boundaries[index])), columns.map(item => item.total)), {replaceMerge: ['series']});
  } else chart.setOption(option(cost && sameX ? 300 : 0, columns.map(item => gradientStops(item.segments)), columns.map(item => item.total)), {replaceMerge: ['series']});
}

function makeLineRenderer(chart, x, values) {
  const colors = theme();
  const axis = niceYAxis(Math.max(0, ...values), true);
  axis.labelWidth = yLabelWidth(axis.ticks, value => Number(value).toLocaleString('en-US'));
  axis.categories = x.length;
  const one = x.length === 1 && values.length === 1 && values[0] !== 0;
  chart.setOption({animation: false, textStyle: {fontFamily: FONT}, ...baseAxes(x, axis, colors, null),
    tooltip: {show: values.some(value => value !== 0), confine: true, enterable: true, trigger: 'axis', extraCssText: tooltipCSS,
      formatter: parameters => {const index = parameters[0]?.dataIndex ?? 0; return tooltipDOM(x[index] ?? '', [{label: '请求次数'}], [values[index] ?? 0]);},
      position: (point, params, dom, rect, sizes) => tooltipPosition(point, params, dom, rect, sizes, chart, axis, false), axisPointer: {lineStyle: {color: colors.grid}}},
    series: [{data: values, type: 'line', smooth: true, showSymbol: one, symbolSize: one ? 6 : 4,
      lineStyle: {width: 1.5, color: '#0C70F3'}, areaStyle: {color: '#70B2FE'}, emphasis: {disabled: true}}]});
}

function ensureAssets() {
  if (!document.querySelector('link[data-deeksuck-controls]')) {
    const link = document.createElement('link'); link.rel = 'stylesheet'; link.href = new URL('../deepseek-controls.css', import.meta.url).href;
    link.dataset.deeksuckControls = ''; document.head.append(link);
  }
  if (!chartLibraryPromise) chartLibraryPromise = new Promise((resolve, reject) => {
    if (globalThis.echarts?.version === '5.4.3') return resolve(globalThis.echarts);
    const script = document.createElement('script'); script.src = new URL('../vendor/echarts/echarts.min.js', import.meta.url).href;
    script.onload = () => globalThis.echarts?.version === '5.4.3' ? resolve(globalThis.echarts) : reject(new Error('本地图表库版本不匹配'));
    script.onerror = () => {chartLibraryPromise = undefined; reject(new Error('本地图表库加载失败'));}; document.head.append(script);
  });
  return chartLibraryPromise;
}

export function mountUsageCharts(container, data = {series: []}, options = {}) {
  if (!container || typeof container.replaceChildren !== 'function') throw new TypeError('A chart container element is required');
  container.classList.add('ds-ref-controls', 'ds-ref-usage-charts');
  const cards = {};
  for (const [key, title] of [['cost', '消费金额'], ['requests', 'API 请求次数'], ['tokens', 'Tokens']]) {
    const card = document.createElement('section'); card.className = `ds-ref-chart-card ds-ref-chart-card--${key}`;
    card.innerHTML = `<div class="ds-ref-chart-heading"><span>${title}</span><span class="ds-ref-chart-summary"></span></div><div class="ds-ref-chart-body"><div class="ds-ref-chart-canvas" role="img" aria-label="${title}"></div><div class="ds-ref-chart-empty">暂无数据</div></div>`;
    cards[key] = {card, canvas: card.querySelector('.ds-ref-chart-canvas'), summary: card.querySelector('.ds-ref-chart-summary'), empty: card.querySelector('.ds-ref-chart-empty')};
  }
  container.replaceChildren(cards.cost.card, cards.requests.card, cards.tokens.card);
  let current = data, settings = {...options}, destroyed = false, charts, rowValues = [], resizeObserver;
  const barStates = {cost: {}, tokens: {}};
  const cleanups = [];
  const resize = () => {if (destroyed) return; container.classList.toggle('ds-ref-usage-charts--narrow', container.getBoundingClientRect().width <= 720); if (charts) Object.values(charts).forEach(chart => chart.resize());};
  function apply() {
    if (!charts || destroyed) return;
    const rows = normalizeUsageRows(current); rowValues = rows;
    const x = rows.map(row => row.date), currency = current?.currency ?? 'Credits';
    const cost = costSeries(rows, settings.groupBy ?? 'model');
    const costColors = cost.map((_, index) => ((settings.groupBy === 'apiKey' ? KEY_COLORS : MODEL_COLORS)[index % (settings.groupBy === 'apiKey' ? KEY_COLORS.length : MODEL_COLORS.length)]));
    const tokens = tokenSeries(rows), tokenColors = tokens.map((_, index) => TOKEN_COLORS[index % TOKEN_COLORS.length]);
    const requests = rows.map(row => number(row.requests));
    makeBarRenderer(charts.cost, barStates.cost, x, cost, costColors, {radius: 4, cost: true, currency});
    makeLineRenderer(charts.requests, x, requests);
    makeBarRenderer(charts.tokens, barStates.tokens, x, tokens, tokenColors, {radius: 2, cost: false, currency});
    const totals = {cost: cost.reduce((sum, item) => sum + item.total, 0), requests: requests.reduce((sum, value) => sum + value, 0),
      tokens: rows.reduce((sum, row) => sum + (finite(row.total_tokens) ? number(row.total_tokens) : number(row.input_tokens) + number(row.output_tokens)), 0)};
    for (const key of Object.keys(cards)) {cards[key].summary.textContent = rows.length ? `${fullNumber(totals[key])}${key === 'cost' ? ` ${currency}` : ''}` : ''; cards[key].empty.hidden = totals[key] !== 0;}
    resize();
  }
  function connect(chart, element) {
    let activeIndex = null, lastTouch = 0, hidden = false;
    const pointer = event => {activeIndex = event.dataIndex ?? event.axesInfo?.find(axis => axis.axisDim === 'x')?.value ?? null;};
    const globalOut = () => {activeIndex = null;};
    const touch = () => {lastTouch = Date.now();};
    const click = event => {
      const kind = event.pointerType || (lastTouch > 0 && Date.now() - lastTouch < 700 ? 'touch' : 'mouse');
      if (kind !== 'mouse' || !Number.isInteger(activeIndex) || !/^\d{4}-\d{2}-\d{2}$/.test(rowValues[activeIndex]?.date ?? '')) return;
      if (!element.querySelector('svg')?.contains(event.target)) return;
      settings.onCategoryClick?.({dataIndex: activeIndex, xValue: rowValues[activeIndex].date, date: rowValues[activeIndex].date, pointerType: kind, nativeEvent: event});
    };
    const hide = () => {if (!hidden) {hidden = true; chart.setOption({tooltip: {transitionDuration: 0}});}};
    const show = () => {if (hidden) {hidden = false; chart.setOption({tooltip: {transitionDuration: .4}});}};
    chart.on('updateAxisPointer', pointer); chart.on('globalout', globalOut);
    if (element === cards.cost.canvas || element === cards.tokens.canvas) {chart.on('hidetip', hide); chart.on('showtip', show);}
    element.addEventListener('click', click); element.addEventListener('touchstart', touch, {passive: true});
    cleanups.push(() => {element.removeEventListener('click', click); element.removeEventListener('touchstart', touch);});
  }
  const outsideTouch = event => {for (const item of Object.values(cards)) if (!item.canvas.contains(event.target)) {for (const child of item.canvas.children) child.dispatchEvent(new MouseEvent('mouseleave')); charts?.[Object.entries(cards).find(([, value]) => value === item)?.[0]]?.dispatchAction({type: 'hideTip'});}};
  const ready = ensureAssets().then(library => {
    if (destroyed) return controller;
    charts = Object.fromEntries(Object.entries(cards).map(([key, item]) => [key, library.init(item.canvas, null, {renderer: 'svg'})]));
    for (const [key, chart] of Object.entries(charts)) connect(chart, cards[key].canvas);
    if (typeof ResizeObserver !== 'undefined') {resizeObserver = new ResizeObserver(resize); resizeObserver.observe(container);}
    else {window.addEventListener('resize', resize); cleanups.push(() => window.removeEventListener('resize', resize));}
    document.addEventListener('touchstart', outsideTouch, {passive: true});
    const colorScheme = matchMedia('(prefers-color-scheme: dark)'); colorScheme.addEventListener('change', apply); cleanups.push(() => colorScheme.removeEventListener('change', apply));
    apply(); return controller;
  }).catch(error => {if (!destroyed) {cards.cost.empty.textContent = error.message; settings.onError?.(error);} throw error;});
  const controller = {ready, update(next, nextOptions = {}) {current = next ?? {series: []}; settings = {...settings, ...nextOptions}; apply();}, resize,
    get instances() {return charts ?? {};}, destroy() {if (destroyed) return; destroyed = true; resizeObserver?.disconnect(); cleanups.forEach(cleanup => cleanup()); document.removeEventListener('touchstart', outsideTouch); Object.values(charts ?? {}).forEach(chart => chart.dispose()); container.replaceChildren();}};
  return controller;
}
