// Resolve only Gloom's native mention format. The app server supplies both
// catalogs. Neither the destination in the message nor a model-generated
// string can select a file outside the active installed marketplace.
import {constants} from 'node:fs';
import {open,realpath} from 'node:fs/promises';
import {basename,join,relative,resolve,sep} from 'node:path';
import {buildActivatedSkillsPromptBlock,buildSkillMentionMarkdown,parseMentionMarkdown,
 readSkillFrontmatter,readSkillMentionLinks} from './upstream-services.mjs';

const stable=/^[A-Za-z0-9][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9._-]*$/;
const maxBytes=1024*1024;

async function readInstalled(entry,cache,pid){
 const [name,marketplace]=pid.split('@');
 const root=join(cache,marketplace,name);
 const file=entry.path;
 if(basename(file)!=='SKILL.md'||!file.startsWith(root+sep)||resolve(file)!==file||
    relative(root,file).split(sep).length<2||await realpath(file)!==file)
  throw Error('插件技能路径与当前安装目录不一致，请重新选择技能');
 const handle=await open(file,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
 try{
  const info=await handle.stat();
  if(!info.isFile()||info.size>maxBytes)throw Error('插件技能必须是可读取的 SKILL.md 文件，最大 1 MiB');
  const parsed=readSkillFrontmatter(await handle.readFile('utf8'));
  const body=parsed.body.trim();
  if(!body||(parsed.name?.trim()&&parsed.name.trim()!==entry.name))
   throw Error('插件技能内容已更改，请重新选择技能');
  return {name:entry.name,path:file,body};
 }finally{await handle.close();}
}

export async function resolvePluginContext({profile,workspace,prompt,agent}){
 if(!prompt.includes('[$')&&!prompt.includes('](plugin://'))return {};
 const cache=resolve(profile,'..','kernel-homes','zcode','plugins','cache');
 const links=readSkillMentionLinks(prompt).filter(link=>link.path.startsWith(cache+sep));
 const ids=[...new Set(parseMentionMarkdown(prompt).filter(p=>p.type==='plugin'&&p.pluginId).map(p=>p.pluginId))];
 if(!links.length&&!ids.length)return {};
 if(ids.length+new Set(links.map(link=>link.path)).size>32)
  throw Error('本轮引用的插件过多，请分开发送');
 const scope={workspacePath:workspace};
 const {plugins}=await agent.getPluginReferenceCatalog(scope);
 const enabled=plugins.filter(p=>p.enabled&&stable.test(p.pluginId)&&p.pluginId===p.name+'@'+p.marketplace&&
  !p.conflictingPluginIds?.length);
 const picked=ids.map(id=>enabled.find(p=>p.pluginId===id));
 if(picked.some(item=>!item))throw Error('引用的插件未启用或存在冲突，请在插件市场检查后重新选择');
 const nativeOnly=picked.some(p=>p.skillQualifiedNames?.length!==1||p.mcpServerNames?.length||p.subagentNames?.length);
 if(!links.length&&nativeOnly)return {nativePlugin:true};
 const {skills}=await agent.getSkillReferenceCatalog(scope);
 const available=new Map();
 for(const entry of skills){
  if(!entry.enabled||entry.scope!=='plugin'||typeof entry.path!=='string'||!entry.path.startsWith(cache+sep))continue;
  const key=entry.pluginName+':'+entry.name;
  const pid=enabled.find(p=>p.name===entry.pluginName&&p.skillQualifiedNames?.includes(key)&&
   entry.path.startsWith(join(cache,p.marketplace,p.name)+sep))?.pluginId;
  if(pid)available.set(entry.path,{entry,pid});
 }
 // A stale link must fail even if a second, still-current link was sent with it.
 const selected=new Map();
 const mentions=new Set();
 for(const link of links){
  const item=available.get(link.path);
  if(!item||link.markdown!==buildSkillMentionMarkdown(item.entry.name,item.entry.path))
   throw Error('此插件技能已停用或版本已变化，请在输入框重新选择');
  selected.set(link.path,item);
  mentions.add(link.markdown);
 }
 if(!nativeOnly)for(const pid of ids){
  const matches=[...available.values()].filter(item=>item.pid===pid);
  if(matches.length!==1)throw Error('插件技能目录已变化，请重新选择');
  selected.set(matches[0].entry.path,matches[0]);
 }
 const entries=[];
 let used=0;
 for(const {entry,pid} of selected.values()){
  const skill=await readInstalled(entry,cache,pid);
  used+=Buffer.byteLength(skill.body);
  if(used>maxBytes)throw Error('本轮引用的插件技能过大，请分开发送');
  entries.push(skill);
 }
 const activated=entries.length?buildActivatedSkillsPromptBlock(entries):'';
 if(Buffer.byteLength(activated)>maxBytes)throw Error('本轮引用的插件技能过大，请分开发送');
 return {nativePlugin:nativeOnly,mentions:[...mentions],activatedSkillNames:entries.map(e=>e.name),activated};
}

// A linked plugin skill may have the same name as a personal skill. Keep
// the user's original Markdown, but don't activate personal skills by link.
export async function mergeSkillContext({workspace,prompt,plugins,skills}){
 let ordinaryPrompt=prompt;
 for(const mention of plugins.mentions??[])ordinaryPrompt=ordinaryPrompt.replaceAll(mention,' ');
 const ordinary=await skills.buildPromptContext({workspacePath:workspace,prompt:ordinaryPrompt});
 if(!plugins.activated&&!plugins.nativePlugin)return ordinary;
 if(!ordinary.prompt.startsWith(ordinaryPrompt))throw Error('无法合并技能上下文，请重新选择');
 return {...ordinary,prompt:prompt+ordinary.prompt.slice(ordinaryPrompt.length),
  pluginContext:plugins.activated,nativePlugin:plugins.nativePlugin,
  activatedSkillNames:[...new Set([...ordinary.activatedSkillNames,...(plugins.activatedSkillNames??[])])]};
}
