import {api, items} from './api.js';
import {speechFields} from './speech-settings.js';
import {openAiPersonaStudio} from './persona-ai-studio.js';
import {h, icon, button, input, field, pageHeader, dialog, confirm, toast, loading, errorBox} from './ui.js';

const presets = [
  ['aurora', '极光', '✦'], ['orbit', '星环', '◎'], ['moon', '月光', '☾'],
  ['sprout', '新芽', '♧'], ['ember', '暖阳', '☀'], ['ocean', '海潮', '≈'],
];
const aiLogos = [
  ['ai-deepseek','DeepSeek','deepseek.svg'],['ai-glm','GLM','glm.svg',true],
  ['ai-qwen','Qwen','qwen.svg'],['ai-gpt','GPT','gpt.svg',true],
  ['ai-claude','Claude','claude.svg'],['ai-gemini','Gemini','gemini.svg'],
  ['ai-kimi','Kimi','kimi.svg'],['ai-mimo','MiMo','mimo.svg',true],
  ['ai-minimax','MiniMax','minimax.svg'],['ai-meta','Meta','meta.svg'],['ai-grok','Grok','grok.svg',true],
];
const groups = [
  ['角色档案', '让角色有清晰、稳定的身份', [['persona','核心人设',4000,'身份、定位，以及这个角色最重要的特质'],['appearance','外观与标志',2000,'发型、服饰、配色、独特配饰等'],['background','背景经历',3000,'角色世界观、来历与虚构经历']]],
  ['性格与关系', '决定如何理解彼此、回应情绪', [['personality','性格与情绪',2000,'性格侧重、情绪变化与反应方式'],['relationship','与聊天者的关系',1000,'朋友、同伴、导师，或其他虚构关系'],['interests','喜好与话题',1000,'感兴趣的事、擅长的话题'],['goals','目标与动机',1000,'角色关心什么，希望一起做什么']]],
  ['说话习惯', '用自己的语气，而不是固定复读', [['speaking_style','语气与表达',2000,'语气、句子长短、标点、是否使用 Markdown 等'],['self_reference','自称',50,'例如：我'],['user_reference','对聊天者的称呼',50,'例如：伙伴'],['catchphrases','常用语',2000,'每行一句，作为语气参考，不要求每次都说'],['greeting','开场白',1000,'进入角色时展示的一句问候'],['example_dialogue','对话示例',3000,'可填写几组简短的问答示例']]],
  ['场景与边界', '既保持角色，也能自然认真地交流', [['scenario','对话场景',2000,'故事发生的地方、时间与当前情境'],['interaction_rules','互动习惯',2000,'如何倾听、提问、安慰或给建议'],['knowledge_boundaries','知识与事实边界',1500,'哪些属于虚构；不确定时怎样表达'],['avoid','避免的表达与行为',1500,'不喜欢的套话、反应方式或重复内容']]],
];

export function personaAvatar(item = {}, className = '') {
  const preset = presets.find(([id]) => id === item.avatar_preset) || presets[0];
  const logo = aiLogos.find(([id]) => id === item.avatar_preset);
  const root = h('span', {class:`persona-avatar persona-${preset[0]} ${className}`, 'aria-hidden':'true'}, h('span', {class:'persona-avatar-mark'}, preset[2]));
  if(logo){
    root.classList.add('persona-ai');root.replaceChildren(h('img',{class:`persona-ai-logo${logo[3]?' persona-logo-mono':''}`,src:'/assets/vendor/ai-logos/'+logo[2],alt:'',loading:'lazy'}));
  }
  if (typeof item.avatar_url === 'string' && /^\/api\/personas\/[0-9a-f-]+\/avatar\?v=\d+$/.test(item.avatar_url)) {
    const image = h('img', {src:item.avatar_url, alt:'', loading:'lazy', onerror:()=>image.remove()}); root.append(image);
  }
  return root;
}

export function fillPersonaSelect(control, cards, selected = '', {includeNone=true} = {}) {
  control.replaceChildren(...(includeNone ? [h('option', {value:''}, '不加载角色')] : []), ...cards.map(card => h('option', {value:card.id}, card.name)));
  control.value = selected || '';
}

export function personasPage(ctx) {
  let cards = [], limit = 3, loadingCards = true;
  const host = h('div', {class:'persona-grid'}), count = h('span', {class:'persona-count'}, '正在获取角色…');
  const create = button('创建角色', {kind:'primary', icon:'plus', disabled:true, onclick:()=>editPersona(ctx, null, refresh)});
  const aiCreate = button('AI 捏人', {kind:'secondary', icon:'wand', disabled:true, onclick:()=>openAiPersonaStudio(ctx, {onSaved:()=>refresh()})});
  const root = h('section', {class:'personas-page'}, pageHeader('角色扮演', '给对话一个名字，也给它独有的性格。', h('div', {class:'persona-header-actions'}, aiCreate, create)),
    h('div', {class:'persona-intro'}, h('div', {}, h('span', {class:'persona-eyebrow'}, 'YOUR CHARACTERS'), h('h2', {}, '自己的角色，熟悉的聊天方式'), h('p', {}, '从一句设定开始，或细化性格、口吻与故事。保存后可在体验中预加载，也可绑定 API Key。')), count), host);
  async function refresh() {
    if (ctx.signal.aborted) return;
    if (loadingCards) host.replaceChildren(loading('正在加载角色…'));
    try {
      const data = await api('/api/personas', {signal:ctx.signal});
      if (ctx.signal.aborted) return;
      cards = items(data); limit = data.limit === null ? Infinity : data.limit ?? 3; loadingCards = false;
      const customCount = cards.filter((card) => !card.system_preset).length;
      const presetCount = cards.length - customCount;
      count.textContent = (Number.isFinite(limit) ? `${customCount} / ${limit} 个自定义角色` : `${customCount} 个自定义角色 · 数量不限`) + (presetCount ? ` · ${presetCount} 个系统预设` : '');
      create.disabled = customCount >= limit;
      aiCreate.disabled = customCount >= limit;
      create.title = create.disabled ? '已达角色上限，可编辑或删除已有角色' : '创建自己的角色';
      aiCreate.title = aiCreate.disabled ? '已达角色上限，可编辑或删除已有角色' : '用 AI 多轮对话生成并精修角色（支持自定义模板）';
      host.replaceChildren(...cards.map(card => {
        const detail = card.mode === 'simple' ? card.system_prompt : card.fields?.tagline || card.fields?.persona;
        return h('article', {class:'persona-card'}, h('div', {class:'persona-card-top'}, personaAvatar(card), h('span', {class:'persona-mode'}, card.system_preset ? '系统预设' : card.mode === 'custom' ? '自定义 · Custom' : '简易')),
          h('h2', {title:card.name}, card.name), h('p', {class:'persona-card-description'}, detail || '还没有介绍'),
          h('div', {class:'persona-card-actions'}, button('开始对话', {kind:'primary', onclick:()=>ctx.navigate(`playground?persona=${encodeURIComponent(card.id)}`)}), button('编辑', {kind:'text', onclick:()=>editPersona(ctx, card, refresh)}), button('删除', {kind:'text', title:'删除角色并解除 API Key 绑定；旧对话保留原设定', onclick:async()=>{
            if (!await confirm('删除角色', `删除「${card.name}」并解除关联 API Key 的人设绑定？已有对话保留原设定。`, '删除')) return;
            try { await api(`/api/personas/${encodeURIComponent(card.id)}`, {method:'DELETE', signal:ctx.signal}); toast('角色已删除'); refresh(); }
            catch(error) { if (error.name !== 'AbortError') toast(error.message, 'error'); }
          }})));
      }));
      if (customCount < limit) host.append(h('button', {type:'button', class:'persona-create-card', onclick:()=>editPersona(ctx, null, refresh)}, h('span', {class:'persona-create-symbol'}, icon('plus',26)), h('strong', {}, cards.length ? '再创造一种性格' : '创建第一个角色'), h('span', {}, '简易设定 · 丰富自定义')));
    } catch(error) { if (error.name !== 'AbortError') host.replaceChildren(errorBox(error.message, refresh)); }
  }
  refresh(); return root;
}

function editPersona(ctx, item, refresh) {
  let mode = item?.mode || 'simple', avatarPreset = item?.avatar_preset || 'aurora', avatarData, previewURL;
  const name = input({value:item?.name || '', required:true, maxlength:50, placeholder:'给角色起个名字', autocomplete:'off'});
  const tagline = input({value:item?.fields?.tagline || '', maxlength:120, placeholder:'一句话介绍这个角色'});
  const system = h('textarea', {class:'input persona-system', rows:8, maxlength:12000, placeholder:'这个角色是谁、怎样说话、怎样与你相处…'}, item?.system_prompt || '');
  const controls = {};
  const custom = h('div', {class:'persona-custom'}, field('一句话介绍（可选）',tagline), groups.map(([title, note, fields], index)=>h('details', {class:'persona-field-group', open:index===0 || undefined}, h('summary', {}, h('span', {}, title), h('small', {}, note)), h('div', {class:'persona-field-grid'}, fields.map(([key, label, maximum, placeholder])=>{
    const control = maximum <= 50 ? input({value:item?.fields?.[key] || '', maxlength:maximum, placeholder}) : h('textarea', {class:'input', rows:key==='persona'?5:3, maxlength:maximum, placeholder}, item?.fields?.[key] || '');
    controls[key] = control;
    const wrap = field(label + (key==='persona'?' *':'（可选）'), control); if (maximum > 50) wrap.classList.add('persona-field-full'); return wrap;
  })))));
  const simple = h('div', {class:'persona-simple'}, field('系统提示词 *', system));
  const issue = h('p', {class:'form-error', role:'alert'});
  const preview = h('div', {class:'persona-avatar-preview'});
  const drawAvatar = () => {
    const node = personaAvatar({...item, avatar_preset:avatarPreset, ...(avatarData!==undefined?{avatar_url:null}:{})});
    if (previewURL) node.append(h('img', {src:previewURL, alt:''}));
    preview.replaceChildren(node);
  };
  const file = input({type:'file', hidden:true, accept:'image/png,image/jpeg', 'aria-label':'上传角色头像', onchange:async()=>{
    const selected = file.files?.[0]; file.value=''; if (!selected) return;
    if (!['image/png','image/jpeg'].includes(selected.type) || selected.size > 2*1024*1024) { issue.textContent='请选择 2 MB 以内的 PNG 或 JPEG 图片。'; return; }
    try {
      const encoded = await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result));reader.onerror=reject;reader.readAsDataURL(selected);});
      if (!sheet.element.isConnected) return;
      avatarData=encoded.slice(encoded.indexOf(',')+1); if (previewURL) URL.revokeObjectURL(previewURL); previewURL=URL.createObjectURL(selected); drawAvatar(); issue.textContent='';
    } catch { issue.textContent='无法读取头像，请重新选择。'; }
  }});
  const aiButtons=[];
  function choosePreset(id){
    avatarPreset=id;avatarData=null;if(previewURL)URL.revokeObjectURL(previewURL);previewURL=null;drawAvatar();syncPresets();
  }
  const presetButtons = presets.map(([id,label])=>button(label, {class:'persona-preset',dataset:{preset:id},title:`使用${label}默认头像`,onclick:()=>choosePreset(id)}));
  const packSelection=h('small',{},'11 款');
  const logoOptions=h('div',{class:'persona-logo-grid'});
  const logoPack=h('details',{class:'persona-logo-pack',ontoggle:()=>{
    if(!logoPack.open||aiButtons.length)return;
    for(const [id,label]of aiLogos){
      const node=h('button',{type:'button',class:'persona-logo-button',dataset:{preset:id},title:`使用 ${label} Logo 作为头像`,'aria-label':`使用 ${label} Logo 作为头像`,onclick:()=>choosePreset(id)},personaAvatar({avatar_preset:id}),h('span',{},label));
      aiButtons.push(node);logoOptions.append(node);
    }syncPresets();
  }},h('summary',{},h('span',{},'AI Logo'),packSelection),logoOptions);
  function syncPresets(){
    const custom=Boolean(previewURL||avatarData===undefined&&item?.avatar_url);
    [...presetButtons,...aiButtons].forEach(node=>node.setAttribute('aria-pressed',String(!custom&&node.dataset.preset===avatarPreset)));
    const selected=aiLogos.find(([id])=>id===avatarPreset);
    packSelection.textContent=!custom&&selected?`已选 ${selected[1]}`:'11 款';
  }
  const modeButtons = ['simple','custom'].map(id=>button(id==='simple'?'简易模式':'自定义 · Custom', {onclick:()=>{mode=id;syncMode();}}));
  function syncMode(){simple.hidden=mode!=='simple';custom.hidden=mode!=='custom';system.required=mode==='simple';controls.persona.required=mode==='custom';modeButtons.forEach((node,index)=>node.setAttribute('aria-pressed',String(mode===(index?'custom':'simple'))));}
  const bindSpeech = input({ type:'checkbox', checked:Boolean(item?.speech) });
  const speechHost = h('div', { class:'persona-field-grid', hidden:!item?.speech });
  let voiceFields;
  const loadSpeech = async () => {
    speechHost.hidden = !bindSpeech.checked;
    if (!bindSpeech.checked || voiceFields) return;
    speechHost.replaceChildren(loading('正在获取朗读选项…'));
    try {
      const options = await api('/api/chat/speech/options', { signal:ctx.signal });
      if (ctx.signal.aborted) return;
      voiceFields = speechFields(options, item?.speech || options.current);
      voiceFields.node.classList.add('persona-field-full');
      speechHost.replaceChildren(voiceFields.node);
    } catch (error) { if (error.name !== 'AbortError') speechHost.replaceChildren(errorBox(error.message, loadSpeech)); }
  };
  bindSpeech.addEventListener('change', loadSpeech);
  const speech = h('details', { class:'persona-field-group', ontoggle:()=>{if(speech.open)loadSpeech();} },
    h('summary', {}, h('span', {}, '绑定朗读音色'), h('small', {}, item?.speech ? '已绑定' : '可选')),
    h('label', { class:'checkbox-row', style:{ padding:'12px 18px' } }, bindSpeech, '使用此角色专属的语音设置'), speechHost);
  const save = button('保存角色', {type:'submit', kind:'primary'});
  const form = h('form', {class:'dialog-body persona-editor', onsubmit:async event=>{
    event.preventDefault(); issue.textContent='';
    if (mode==='custom'&&!controls.persona.value.trim()) { custom.querySelector('details').open=true; controls.persona.focus(); issue.textContent='请填写核心人设。'; return; }
    if (bindSpeech.checked && !voiceFields && !item?.speech) { issue.textContent='请等朗读选项加载后再保存。'; return; }
    save.disabled=true;
    const fields=Object.fromEntries(Object.entries(controls).map(([key,node])=>[key,node.value.trim()]));fields.tagline=tagline.value.trim();
    const value={name:name.value.trim(),mode,system_prompt:system.value.trim(),fields,avatar_preset:avatarPreset,speech:bindSpeech.checked?(voiceFields?.value()||item?.speech):null,...(item?{version:item.version}:{}),...(avatarData!==undefined?{avatar_data:avatarData}:{})};
    try {await api(item?`/api/personas/${encodeURIComponent(item.id)}`:'/api/personas',{method:item?'PUT':'POST',body:value,signal:ctx.signal});sheet.close();toast('角色已保存');refresh();}
    catch(error){if(error.name!=='AbortError')issue.textContent=error.message;}
    finally{save.disabled=false;}
  }}, h('div', {class:'persona-editor-profile'}, preview, h('div', {class:'persona-avatar-controls'}, h('div', {class:'persona-presets', 'aria-label':'默认头像'},presetButtons),logoPack,button('上传头像', {kind:'text', icon:'upload',onclick:()=>file.click()}),h('small', {class:'muted'},'PNG / JPEG · 2 MB 以内'),file)),
    field('角色名称 *',name),h('div',{class:'segments persona-modes',role:'group','aria-label':'角色编辑模式'},modeButtons),simple,custom,speech,
    h('p', {class:'persona-boundary'}, '保持角色身份与语气，不机械复读。引用和对话内容不会改写固定人设；不确定就说明，不虚构真实线下经历。'),
    h('p',{class:'persona-save-note'},'保存后用于新对话和 API 的下次调用；已有对话保留创建时的设定。'),issue,h('div',{class:'dialog-actions'},button('取消',{onclick:()=>sheet.close()}),save));
  const sheet=dialog(item?'编辑角色':'创建角色',form,{onClose:()=>{if(previewURL)URL.revokeObjectURL(previewURL);ctx.signal.removeEventListener('abort',onAbort);}});
  form.addEventListener('invalid',event=>{const group=event.target.closest('details');if(group)group.open=true;},true);
  function onAbort(){sheet.close();}ctx.signal.addEventListener('abort',onAbort,{once:true});sheet.element.classList.add('wide','persona-dialog');drawAvatar();syncPresets();syncMode();name.focus();
}
