import { api, items } from './api.js';
import { personaAvatar } from './personas.js';
import { h, button, input, field, dialog, toast, icon } from './ui.js';

const FIELD_GROUPS = [
  ['角色档案', [['persona', '核心人设', 4], ['appearance', '外观与标志', 2], ['background', '背景经历', 3]]],
  ['性格与关系', [['personality', '性格与情绪', 2], ['relationship', '与聊天者的关系', 2], ['interests', '喜好与话题', 2], ['goals', '目标与动机', 2]]],
  ['说话习惯', [['speaking_style', '语气与表达', 3], ['self_reference', '自称', 1], ['user_reference', '对聊天者的称呼', 1], ['catchphrases', '常用语', 3], ['greeting', '开场白', 2], ['example_dialogue', '对话示例', 4]]],
  ['场景与边界', [['scenario', '对话场景', 2], ['interaction_rules', '互动习惯', 2], ['knowledge_boundaries', '知识与事实边界', 2], ['avoid', '避免的表达与行为', 2]]],
];

const BUILTIN_TEMPLATES = {
  none: { label: '站点默认模板（无需额外填写）', text: '' },
  historical: {
    label: '历史 / 政治人物考据模板',
    text: `1. 身份与历史坐标（时代、阵营、核心功过）
2. 真实性格与心理底色（保留复杂性，拒绝脸谱化）
3. 核心政治或哲学立场与不可退让的底线
4. 真实语料与说话风格（自称、称呼、常用典故与句式节奏）
5. 2-3 组高张力对话示例
6. 防 OOC 禁忌`,
  },
  fiction: {
    label: '小说 / 戏剧角色模板',
    text: `1. 姓名、表象人设与内在反差
2. 外貌标志与习惯动作
3. 核心执念、过往伤疤与重要关系
4. 说话节奏、口头禅与潜台词习惯
5. 2-3 组不同情绪下的对话样本
6. 互动规则与防出戏禁区`,
  },
};

export function openAiPersonaStudio(ctx, { initialDraft = null, models = null, onApply = null, onSaved = null } = {}) {
  let mode = initialDraft?.mode || 'custom';
  let draft = initialDraft ? JSON.parse(JSON.stringify(initialDraft)) : null;
  let history = [];
  let activeTab = 'chat'; // 'chat' | 'preview' | 'template'
  let busy = false;
  let availableModels = Array.isArray(models) ? models : [];
  let selectedModel = '';
  let customTemplate = '';

  const tabChatBtn = h('button', { type: 'button', class: 'ais-tab', onclick: () => switchTab('chat') }, '对话打磨');
  const tabPreviewBtn = h('button', { type: 'button', class: 'ais-tab', onclick: () => switchTab('preview') }, '设定预览');
  const tabTemplateBtn = h('button', { type: 'button', class: 'ais-tab', onclick: () => switchTab('template') }, '模板与选项');
  const tabBar = h('div', { class: 'ais-tabs', role: 'tablist' }, tabChatBtn, tabPreviewBtn, tabTemplateBtn);

  const chatPane = h('div', { class: 'ais-pane' });
  const previewPane = h('div', { class: 'ais-pane', hidden: true });
  const templatePane = h('div', { class: 'ais-pane', hidden: true });

  const chatLog = h('div', { class: 'ais-chat-log' });
  const promptInput = h('textarea', {
    class: 'ais-input',
    rows: 1,
    maxlength: 4000,
    placeholder: draft ? '输入本轮修改意见，未提及的设定会自动保留…' : '描述你想创建的角色，Enter 发送…',
  });
  const sendBtn = h('button', {
    type: 'button', class: 'gc-send-btn', title: '发送', 'aria-label': '发送',
    onclick: () => submitTurn(),
  }, icon('send', 15));

  const alsoSaveChk = onApply ? input({ type: 'checkbox', checked: false }) : null;
  const primaryBtn = button(onApply ? '填入当前成员' : '存入角色库', {
    kind: 'primary', disabled: !draft,
    onclick: () => finishStudio(),
  });

  function switchTab(next) {
    activeTab = next;
    tabChatBtn.classList.toggle('active', next === 'chat');
    tabPreviewBtn.classList.toggle('active', next === 'preview');
    tabTemplateBtn.classList.toggle('active', next === 'template');
    chatPane.hidden = next !== 'chat';
    previewPane.hidden = next !== 'preview';
    templatePane.hidden = next !== 'template';
    if (next === 'preview') renderPreviewPane();
  }

  function renderDraftSummaryCard(item, changed) {
    if (!item) return null;
    const summary = item.mode === 'simple'
      ? (item.system_prompt || '').slice(0, 140)
      : (item.fields?.tagline || item.fields?.persona || '').slice(0, 140);
    const styleNote = item.mode === 'custom' ? (item.fields?.speaking_style || '').slice(0, 90) : '';
    return h('div', { class: 'ais-summary-card' },
      h('div', { class: 'ais-summary-head' },
        personaAvatar(item, 'gc-avatar-xs'),
        h('strong', {}, item.name || '未命名角色'),
        h('span', { class: 'ais-muted' }, item.mode === 'simple' ? '简易' : '自定义'),
        h('button', {
          type: 'button', class: 'ais-link',
          onclick: () => switchTab('preview'),
        }, '查看 / 微调 →'),
      ),
      summary && h('p', { class: 'ais-summary-text' }, summary),
      styleNote && h('p', { class: 'ais-summary-sub' }, `语气：${styleNote}`),
      changed?.length ? h('div', { class: 'ais-summary-changed' }, `本轮更新：${changed.slice(0, 5).join('、')}`) : null,
    );
  }

  function renderChatLog() {
    primaryBtn.disabled = !draft || busy;
    tabPreviewBtn.textContent = draft ? `设定预览（${draft.name || '草稿'}）` : '设定预览';

    if (!history.length) {
      chatLog.replaceChildren(
        h('div', { class: 'ais-empty' },
          h('p', {}, '说一句角色想法，AI 会为你生成完整人设；随后可连续提修改意见逐轮打磨。需要按自有模板生成时，可切到上方「模板与选项」。'),
          h('div', { class: 'ais-samples' }, [
            '创建一个贴合《三国演义》原著的周瑜，雄姿英发、心高气傲',
            '创建一个冷幽默的赛博侦探，说话短促克制',
            '创建一个考据严谨的晚清名臣李鸿章，老辣务实',
          ].map((text) => h('button', {
            type: 'button', class: 'ais-sample',
            onclick: () => { promptInput.value = text; promptInput.focus(); },
          }, text))),
        )
      );
      return;
    }

    chatLog.replaceChildren(...history.map((turn) => {
      if (turn.role === 'user') {
        return h('div', { class: 'ais-turn ais-turn-user' },
          h('div', { class: 'ais-user-bubble' }, turn.content));
      }
      return h('div', { class: 'ais-turn ais-turn-ai' },
        h('div', { class: 'ais-ai-reply' }, turn.content),
        turn.snapshot && renderDraftSummaryCard(turn.snapshot, turn.changed),
      );
    }));
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  function renderPreviewPane() {
    if (!draft) {
      previewPane.replaceChildren(h('div', { class: 'ais-empty' }, h('p', {}, '尚未生成角色设定，请先在「对话打磨」中描述你想创建的角色。')));
      return;
    }
    const nameEl = input({ value: draft.name || '', maxlength: 50, placeholder: '角色名称', oninput: () => { draft.name = nameEl.value; tabPreviewBtn.textContent = `设定预览（${draft.name || '草稿'}）`; } });

    if (mode === 'simple') {
      const ta = h('textarea', {
        class: 'input', rows: 12, maxlength: 12000,
        placeholder: '输入角色系统提示词…',
        oninput: () => { draft.system_prompt = ta.value; },
      }, draft.system_prompt || '');
      previewPane.replaceChildren(
        h('div', { class: 'ais-form-stack' }, field('角色名称', nameEl), field('系统提示词', ta)),
      );
      return;
    }

    const fields = draft.fields || (draft.fields = {});
    const taglineEl = input({ value: fields.tagline || '', maxlength: 120, placeholder: '一句话介绍', oninput: () => { fields.tagline = taglineEl.value; } });

    const groups = FIELD_GROUPS.map(([title, rows], idx) => {
      const filled = rows.filter(([k]) => Boolean((fields[k] || '').trim())).length;
      return h('details', { class: 'persona-field-group', open: idx === 0 || undefined },
        h('summary', {}, h('span', {}, title), h('small', {}, `已填 ${filled}/${rows.length}`)),
        h('div', { class: 'ais-group-fields' }, rows.map(([key, label, r]) => {
          const ctrl = r === 1
            ? input({ value: fields[key] || '', placeholder: label, oninput: () => { fields[key] = ctrl.value; } })
            : h('textarea', { class: 'input', rows: r, placeholder: label, oninput: () => { fields[key] = ctrl.value; } }, fields[key] || '');
          return field(label, ctrl);
        })),
      );
    });

    previewPane.replaceChildren(
      h('div', { class: 'ais-form-stack' },
        h('div', { class: 'ais-preview-top' }, field('角色名称', nameEl), field('一句话介绍', taglineEl)),
        ...groups),
    );
  }

  function renderTemplatePane() {
    const modeSel = h('select', { class: 'input' }, [
      h('option', { value: 'custom', selected: mode === 'custom' }, '自定义模式（18 项结构化字段）'),
      h('option', { value: 'simple', selected: mode === 'simple' }, '简易模式（单段系统提示词）'),
    ]);
    modeSel.addEventListener('change', () => { mode = modeSel.value; if (draft) draft.mode = mode; });

    const modelSel = h('select', { class: 'input' }, [
      h('option', { value: '', selected: !selectedModel }, '自动选择可用模型'),
      ...availableModels.map((m) => {
        const id = m.model_id || m.id;
        return h('option', { value: id, selected: selectedModel === id }, m.name || id);
      }),
    ]);
    modelSel.addEventListener('change', () => { selectedModel = modelSel.value; });

    const tplSel = h('select', { class: 'input' },
      Object.entries(BUILTIN_TEMPLATES).map(([k, v]) => h('option', { value: k }, v.label)));
    const tplTa = h('textarea', {
      class: 'input', rows: 8, maxlength: 6000,
      placeholder: '粘贴你的专属角色设定模板（任意文本、Markdown 或字段清单），AI 将严格按模板维度生成并逐轮修改…',
      oninput: () => { customTemplate = tplTa.value; },
    }, customTemplate);
    tplSel.addEventListener('change', () => {
      const preset = BUILTIN_TEMPLATES[tplSel.value];
      if (preset) { customTemplate = preset.text; tplTa.value = preset.text; }
    });

    templatePane.replaceChildren(
      h('div', { class: 'ais-form-stack' },
        h('div', { class: 'ais-preview-top' }, field('人设模式', modeSel), field('生成模型', modelSel)),
        field('参考模板', tplSel),
        field('自定义模板内容（可选）', tplTa)),
    );
  }

  async function submitTurn() {
    const instruction = promptInput.value.trim();
    if (!instruction || busy) return;
    busy = true;
    sendBtn.disabled = true;
    promptInput.value = '';
    promptInput.style.height = 'auto';
    const prevHistory = history.map(({ role, content }) => ({ role, content }));
    history.push({ role: 'user', content: instruction });
    history.push({ role: 'assistant', content: '正在构思角色设定…', pending: true });
    renderChatLog();
    try {
      const res = await api('/api/personas/ai-draft', {
        method: 'POST', signal: ctx.signal,
        body: {
          mode,
          model: selectedModel || undefined,
          template: customTemplate.trim() || undefined,
          current_draft: draft,
          history: prevHistory,
          instruction,
        },
      });
      draft = res.draft;
      mode = draft.mode || mode;
      history[history.length - 1] = {
        role: 'assistant',
        content: res.reply || '已更新角色设定。',
        changed: res.changed_fields || [],
        snapshot: JSON.parse(JSON.stringify(draft)),
      };
      promptInput.placeholder = '继续输入本轮修改意见，Enter 发送…';
    } catch (error) {
      if (error.name !== 'AbortError') {
        history[history.length - 1] = { role: 'assistant', content: `生成失败：${error.message}` };
        toast(error.message, 'error');
      }
    } finally {
      busy = false;
      sendBtn.disabled = false;
      renderChatLog();
    }
  }

  async function finishStudio() {
    if (!draft || busy) return;
    const payload = {
      name: (draft.name || '').trim() || 'AI 生成角色',
      mode,
      avatar_preset: draft.avatar_preset || 'aurora',
      ...(mode === 'simple'
        ? { system_prompt: (draft.system_prompt || '').trim() || `你是${draft.name}。` }
        : { fields: draft.fields || {} }),
    };
    if (onApply) {
      if (alsoSaveChk?.checked) {
        try {
          const res = await api('/api/personas', { method: 'POST', signal: ctx.signal, body: payload });
          onSaved?.(res.item);
        } catch (error) { if (error.name !== 'AbortError') toast(error.message, 'error'); }
      }
      onApply(JSON.parse(JSON.stringify(draft)));
      sheet.close();
      return;
    }
    primaryBtn.disabled = true;
    try {
      const res = await api('/api/personas', { method: 'POST', signal: ctx.signal, body: payload });
      toast(`已保存角色「${res.item.name}」`);
      onSaved?.(res.item);
      sheet.close();
    } catch (error) {
      if (error.name !== 'AbortError') toast(error.message, 'error');
    } finally {
      primaryBtn.disabled = false;
    }
  }

  promptInput.addEventListener('input', () => {
    promptInput.style.height = 'auto';
    promptInput.style.height = Math.min(promptInput.scrollHeight, 120) + 'px';
  });
  promptInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); submitTurn(); }
  });

  chatPane.append(chatLog, h('div', { class: 'ais-composer' }, promptInput, sendBtn));

  (async () => {
    try {
      if (!availableModels.length) {
        const res = await api('/api/models', { signal: ctx.signal });
        availableModels = items(res).filter((m) => m.type === 'text' && m.enabled !== false);
      }
      renderTemplatePane();
    } catch {}
  })();

  renderTemplatePane();
  renderChatLog();
  switchTab('chat');

  const body = h('div', { class: 'dialog-body ais-body' },
    tabBar,
    chatPane,
    previewPane,
    templatePane,
    h('div', { class: 'dialog-actions ais-actions' },
      alsoSaveChk && h('label', { class: 'gc-chk ais-also-save' }, alsoSaveChk, '同时存入角色库'),
      button('取消', { onclick: () => sheet.close() }),
      primaryBtn),
  );

  const sheet = dialog('AI 创建角色', body, { wide: true });
  promptInput.focus();
  return sheet;
}
