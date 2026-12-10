import { api } from './api.js';
import { button, dialog, field, h, input, select, toast } from './ui.js';

export function speechFields(options, initial) {
  const pick = (entries, key) => select(entries.map(([value, label]) => ({ value, label })), { value: initial[key] });
  const model = pick(options.models.map((entry) => [entry.id, `${entry.name} · ${entry.credits_per_second} 额度/秒`]), 'model');
  const voice = pick(Object.entries(options.voices), 'voice');
  const language = pick(Object.entries(options.languages), 'language');
  const emotion = h('textarea', { class: 'input', rows: 3, maxlength: 500, placeholder: '例如：像终于收到好消息的朋友，带一点惊喜，结尾轻轻笑出来' }, initial.emotion);
  const intensity = input({ type: 'range', min: 0, max: 100, step: 1, value: initial.intensity, 'aria-label': '情绪强度' });
  const strength = h('output', {}, String(initial.intensity));
  const note = h('p', { class: 'muted' });
  const supportsExpression = () => options.models.find((entry) => entry.id === model.value)?.emotion_supported;
  const refreshVoices = (selected) => {
    const available = Object.entries(options.voices).filter(([id]) =>
      supportsExpression() || !options.voices_require_expression?.includes(id));
    voice.replaceChildren(...available.map(([value, label]) => h('option', { value }, label)));
    voice.value = available.some(([id]) => id === selected) ? selected : 'auto';
  };
  const reflect = () => {
    const supported = supportsExpression();
    strength.textContent = intensity.value;
    intensity.disabled = emotion.disabled = !supported;
    note.textContent = supported ? '情绪指令与强度会影响语音表现。' : '0.6B 保留文本停顿和音色，情绪指令适用于 1.7B。';
  };
  const fill = (style) => {
    model.value = style.model; refreshVoices(style.voice); language.value = style.language;
    emotion.value = style.emotion; intensity.value = style.intensity; reflect();
  };
  model.addEventListener('change', () => { refreshVoices(voice.value); reflect(); });
  intensity.addEventListener('input', reflect);
  fill(initial);
  return { node: h('div', { class: 'form-stack' }, field('朗读模型', model), field('音色', voice), field('语言', language),
    field('情绪指令（选填）', emotion), field('情绪强度', h('div', { class: 'row-actions' }, intensity, strength)), note),
  fill, value: () => ({ model: model.value, voice: voice.value, language: language.value, emotion: emotion.value, intensity: Number(intensity.value) }) };
}

export async function speechSettings(ctx) {
  const options = await api('/api/chat/speech/options', { signal: ctx.signal });
  const fields = speechFields(options, options.current);
  const presets = [...options.presets];
  const list = select([], { 'aria-label': '朗读预设' });
  const name = input({ placeholder: '输入新预设名称', maxlength: 32, 'aria-label': '预设名称' });
  const refresh = () => list.replaceChildren(h('option', { value: '' }, '选择已保存预设'),
    ...presets.map((preset) => h('option', { value: preset.name }, preset.name)));
  refresh();
  list.addEventListener('change', () => {
    const preset = presets.find((entry) => entry.name === list.value);
    if (preset) fields.fill(preset.style);
  });
  const save = button('保存设置', { type: 'submit', kind: 'primary' });
  const form = h('form', { class: 'dialog-body form-stack', onsubmit: async (event) => {
    event.preventDefault(); save.disabled = true;
    try {
      await api('/api/chat/speech/options', { method: 'PUT', body: { current: fields.value(), presets }, signal: ctx.signal });
      toast('朗读设置已保存'); sheet.close();
    } catch (error) { toast(error.message, 'error'); }
    finally { save.disabled = false; }
  } }, fields.node, h('div', { class: 'row-actions' }, list, button('删除所选预设', { onclick: () => {
    const index = presets.findIndex((entry) => entry.name === list.value);
    if (index !== -1) { presets.splice(index, 1); refresh(); }
  } })), h('div', { class: 'row-actions' }, name, button('把当前设置存为预设', { onclick: () => {
    const label = name.value.trim();
    if (!label) { name.focus(); return; }
    const item = { name: label, style: fields.value() };
    const index = presets.findIndex((entry) => entry.name === label);
    if (index !== -1) presets.splice(index, 1, item);
    else if (presets.length < 8) presets.push(item);
    else { toast('最多保存 8 个预设', 'error'); return; }
    refresh(); list.value = label;
  } })), h('p', { class: 'muted' }, '角色若绑定了朗读设置，将优先使用角色的设置。已有语音按原模型和音色缓存。'),
  h('div', { class: 'dialog-actions' }, save));
  const close = () => sheet.close();
  const sheet = dialog('朗读设置', form, { onClose: () => ctx.signal.removeEventListener('abort', close) });
  ctx.signal.addEventListener('abort', close, { once: true });
}
