// Native ACP client. OpenCode retains tools, permission prompts and persisted sessions.
import {spawnGuarded as spawn} from '../native-runtime.mjs';
import {spawn as spawnTransport} from 'node:child_process';
import {windowsShell} from '../natsum-dsh/windows-command.mjs';
import {windowsFormatters} from './windows-formatter.mjs';
import {hostFileApproval,hostActions,knowledgeReads,manualApproval} from '../native-runtime.mjs';
import {createGoalBridge,permittedEdit,planDirectory} from './goals.mjs';
import {realpathSync} from 'node:fs';
import {isAbsolute,relative,resolve,sep} from 'node:path';

// ACP distinguishes an ordinary workspace read from an unrestricted permission.
// Never infer permission from a display title or persist an "always" grant.
function localRead(call,workspace,plans){
 if(call?.name!=='read'||call.kind!=='read')return false;
 const target=call.rawInput?.filePath??call.rawInput?.path;
 if(typeof target!=='string'||!target)return false;
 try{
  const paths=[target,...(call.locations??[]).map(l=>l.path)].map(path=>realpathSync(resolve(workspace,path)));
  return [workspace,plans].filter(Boolean).some(folder=>{
   const root=realpathSync(folder);
   return paths.every(path=>{
    const rel=relative(root,path);
    return !isAbsolute(rel)&&rel!=='..'&&!rel.startsWith('..'+sep);
   });
  });
 }catch{return false;}
}
import {fileURLToPath} from 'node:url';
import {modelProtocol,requests,actorMode,actorControls,actorReady,admitActorTurn,emit,loadState,saveState,prompt,instructions,tool,rpcProcess,question,choosePermission,elicit,mcpServers,waitForNativeIdle} from '../native-runtime.mjs';
// OpenCode 把一道允许自填的题编码为 q0 和 q0_custom。Gloom 本身支持
// 同一题的选择和补充，展示时合并，回答时再按原生 ACP 合同拆回。
async function askOpenCode(p){
 const properties=p.requestedSchema?.properties??{};
 const fields=Object.entries(properties).filter(([id])=>/^q\d+$/.test(id));
 if(!fields.length||!Object.keys(properties).every(key=>/^q\d+(?:_custom)?$/.test(key)))
  return elicit(p.message,p.requestedSchema,p);
 const rows=fields.map(([id,field])=>{
  const options=field.oneOf??field.items?.anyOf;
  return {id,header:field.title,question:field.description||field.title||id,multiple:field.type==='array',
   allowFreeText:!!properties[id+'_custom']||!options?.length,
   options:options?.map(o=>({id:o.const,label:o.title??o.const,description:o.description}))};
 });
 const result=await question(rows,p);
 if(result.cancelled)return {action:'cancel'};
 const content={};
 for(const row of rows){
  const answer=result.answers?.[row.id];
  const values=(Array.isArray(answer)?answer:[answer]).filter(v=>typeof v==='string'&&v.trim());
  if(!row.options?.length){if(values.length)content[row.id]=values[0];continue;}
  const offered=new Set(row.options.map(o=>o.id)),selected=values.filter(v=>offered.has(v));
  const custom=values.filter(v=>!offered.has(v)).join('\n');
  if(custom&&!row.allowFreeText)return {action:'cancel'};
  if(selected.length)content[row.id]=row.multiple?selected:selected[0];
  if(custom)content[row.id+'_custom']=custom;
 }
 return {action:'accept',content};
}
let child,rpc,sessionId,backgroundTimer,settled,compactionFailure,goals,isCompact=false;
let startupDiagnostic='';
const submit=(text,images=[])=>rpc.call('session/prompt',{sessionId,prompt:[{type:'text',text},...images]});
const descendants=new Map();
let delegated=false,steerOwner;
try{
 for await(const data of requests()){
 try{
 const runtime={...data.runtime};
 if(runtime.planMode||!['workspace-write','danger-full-access'].includes(runtime.permission))runtime.permission='read-only';
 const state=await loadState(runtime);isCompact=/^\/compact(?:\s|$)/.test(data.messages.at(-1).content.trim());compactionFailure=undefined;
 delegated=false;
 if(!child){
 const protocol=modelProtocol(runtime,{supported:['openai-chat-completions','openai-responses','anthropic-messages','google-generative-ai','google-interactions']}),base=protocol.baseURL,key=process.env.NATSUM_OPENAI_API_KEY;
 const providerPackage={'openai-chat-completions':'openai-compatible','openai-responses':'openai-compatible/responses','anthropic-messages':'anthropic','google-generative-ai':'google','google-interactions':'google/interactions'}[protocol.api];
 if(!/^http:\/\/127\.0\.0\.1:\d+\/v1(?:beta)?$/.test(base)||!key)throw Error('Invalid relay');
 const model={name:data.model,capabilities:{tools:true},body:{...(data.reasoning_effort?{reasoning_effort:data.reasoning_effort}:{}),...(data.max_tokens?{max_tokens:data.max_tokens}:{})},limit:{context:data.limits?.contextWindow??262144,output:data.max_tokens??data.limits?.maxOutputTokens??65536}};
 // Parity with the proven standalone bridge: Natsum drives compaction and
 // titles explicitly. Auto/background compaction otherwise fires mid-turn and
 // fails the whole turn when the summary reply misses the template, and it
 // consumes extra model calls the single-task relay must not pay for.
 const config={update:'disable',share:'disabled',compaction:{auto:false,background:false},snapshots:false,automations:false,providers:{natsum:{name:'Natsum',env:['NATSUM_OPENAI_API_KEY'],package:'@opencode/ai/providers/'+providerPackage,settings:{baseURL:base,apiKey:key},models:{[data.model]:model}}},permissions:[{action:'*',resource:'*',effect:runtime.permission==='danger-full-access'||(runtime.permission==='workspace-write'&&!runtime.approvalPrompts)?'allow':'ask'}]};
 const restrict=(action,effect='deny')=>config.permissions.push({action,resource:'*',effect});
 // 问答本身已由原生表单交给用户，不能在只读时被工具审批提前拒绝。
 restrict('question','allow');
 for(const name of [...knowledgeReads,...hostActions])
  restrict('natsum_host_'+name,'allow');
 const plans=await planDirectory(runtime);
 const readable=call=>localRead(call,runtime.workspace,plans);
 const manual=manualApproval(runtime);
 if(runtime.teamEnabled===false){restrict('task');restrict('subagent');}
 if(runtime.permission==='workspace-write'||manual){
  // external_directory 在 edit 前检查。写入仍逐个解析真实路径，
  // manual 的只读工具不需要再弹出一张通用权限卡。
  restrict('external_directory','ask');
  if(manual){
   for(const action of ['read','grep','glob','webfetch','websearch','natsum_web_*','natsum_host_request_file_change'])restrict(action,'allow');
   if(runtime.teamEnabled!==false)restrict('subagent','allow');
  }
  if(process.env.NATSUM_FILE_TOOLS_ONLY==='1')restrict('shell');
  else if(manual||process.env.NATSUM_WORKSPACE_SANDBOX!=='1')restrict('shell','ask');
  // Ask the bridge for each path even in automatic mode. An in-tree symlink
  // may resolve outside the directory without triggering external_directory.
  restrict('edit','ask');
 }
 if(runtime.permission==='read-only'&&!manual){
  restrict('shell');
  restrict('edit');
  if(!runtime.approvalPrompts){
   for(const action of ['grep','glob','webfetch','websearch','natsum_web_*'])restrict(action,'allow');
   if(runtime.teamEnabled!==false)restrict('subagent','allow');
   restrict('external_directory');
  }
  if(plans){
   config.permissions.push({action:'external_directory',resource:plans+'/*',effect:'allow'},
    {action:'edit',resource:plans+'/*',effect:'ask'});
  }
 }
 if(process.env.NATSUM_AUX_MODEL){
  const id=process.env.NATSUM_AUX_MODEL,providerID='natsum_auxiliary';
  config.providers[providerID]={name:'Natsum auxiliary',env:['NATSUM_OPENAI_API_KEY'],package:'@opencode/ai/providers/openai-compatible',settings:{baseURL:process.env.NATSUM_OPENAI_BASE_URL},models:{[id]:{name:'Natsum 9B summary',capabilities:{tools:true},body:{max_tokens:Number(process.env.NATSUM_AUX_MAX_TOKENS??32768),chat_template_kwargs:{enable_thinking:false}},limit:{context:Number(process.env.NATSUM_AUX_CONTEXT_TOKENS??2097152),output:Number(process.env.NATSUM_AUX_MAX_TOKENS??32768)}}}};
  // V2's small_model migrates to title only. Pin the native compaction agent
  // explicitly, or it would keep using the main conversation model.
  const titleId=process.env.NATSUM_AUX_TITLE_MODEL??id+'-title';
  config.providers[providerID].models[titleId]={name:'Natsum 9B title',capabilities:{tools:false},body:{max_tokens:28,chat_template_kwargs:{enable_thinking:false}},limit:{context:Number(process.env.NATSUM_AUX_CONTEXT_TOKENS??2097152),output:28}};
  config.small_model=providerID+'/'+titleId;
  config.agents={compaction:{model:{providerID,model:id}},title:{model:{providerID,model:titleId}}};
 }
 // Config-level MCP registration is what feeds OpenCode's model-facing tool
 // registry; the session/new mcpServers parameter alone leaves the tools in a
 // pool the prompt never reads (verified against the pinned v2.4.6 binary).
 // Same wire the standalone bridge used: remote, no OAuth, no Code Mode,
 // legacy Streamable HTTP transport, bounded startup/execution timeouts.
 const endpoints=Object.entries(mcpServers());
 // Hosted websearch falls back to a separate API. With the local reader
 // attached, expose just its pair of public tools through the native ACP
 // permission flow. Keep other user MCP servers and approvals unchanged.
 if(endpoints.some(([name])=>name==='natsum_web')){
  restrict('websearch');restrict('webfetch');
 }
 if(endpoints.length)config.mcp={servers:Object.fromEntries(endpoints.map(([name,server])=>[name,{type:'remote',url:server.url,oauth:false,codemode:false,protocol:'legacy',timeout:{startup:12000,execution:180000}}]))};
 const binary=process.env.NATSUM_OPENCODE_BINARY??fileURLToPath(new URL('../../runtime/deps/opencode/opencode'+(process.platform==='win32'?'.exe':''),import.meta.url));
 // The bundled ACP executable always starts its own "serve --stdio" with
 // Bun named pipes. Only its official transport may run outside the token.
 // Disable automatic project plugin loading and permanently deny its stock
 // process launcher. The native tool plugin below owns the confined call.
 const windows=process.platform==='win32'&&!!process.env.NATSUM_WINDOWS_SANDBOX_PREFIX;
 const env={...process.env};
 if(windows||process.platform==='win32'&&process.env.NATSUM_FILE_TOOLS_ONLY==='1'){
  delete env.NATSUM_WINDOWS_SANDBOX_PREFIX;
  env.OPENCODE_CONFIG_PROJECT_DISABLE='1';
  env.OPENCODE_DISABLE_PROJECT_CONFIG='1';
  // Neither project-provided language servers nor editor formatters can
  // start as a side effect of a file edit outside the restricted token.
  config.formatter=windows?await windowsFormatters(runtime):false;
  config.lsp=false;
 }
 if(windows){
  env.SHELL=windowsShell().command;
  // "deny" would remove the tool from the model entirely. The original
  // executor must ask and is always rejected below if the plugin is absent.
  restrict('shell',runtime.permission==='workspace-write'||manual?'ask':'deny');
 }
 goals=await createGoalBridge(runtime,readable,(method,p)=>update(method,p),windows);
 config.plugins=[goals.plugin];
 child=(windows?spawnTransport:spawn)(binary,['acp'],{cwd:runtime.workspace,windowsHide:true,env:{...env,HOME:runtime.profile,XDG_CONFIG_HOME:runtime.profile+'/config',XDG_DATA_HOME:runtime.profile+'/data',XDG_STATE_HOME:runtime.profile+'/state',XDG_CACHE_HOME:runtime.profile+'/cache',OPENCODE_CONFIG_CONTENT:JSON.stringify(config),OPENCODE_DISABLE_AUTOUPDATE:'1',OPENCODE_DISABLE_MODELS_FETCH:'1',OPENCODE_DISABLE_FREE_MODELS:'1'},stdio:['pipe','pipe','pipe']});child.stderr.resume();
 if(process.env.NATSUM_REQUIRE_SANDBOX==='1'){
  // Only the release harness uses a synthetic model and disposable profile.
  // Keep secrets and arbitrary model output out of transport diagnostics.
  child.stderr.on('data',chunk=>{
   const line=String(chunk).replace(/\x1b\[[0-9;]*m/g,'').split(/\r?\n/).find(s=>
    /error|denied|EPERM|EACCES|ENOENT|windows-acl-run|blocked|failed/i.test(s)&&
    !/bearer|authorization|secret|token|password|https?:\/\/|api.?key/i.test(s));
   if(line)startupDiagnostic=line.slice(0,220);
  });
 }
 let replaying=true,lastActivity=Date.now();
 let availableCommands=[];
 const activeChildren=new Set(),backgroundPids=new Set(),denied=new Set(),toolNames=new Map(),toolTitles=new Map(),toolInputs=new Map();
 const observe=()=>{for(const pid of backgroundPids){try{process.kill(pid,0);}catch(error){if(error.code==='ESRCH')backgroundPids.delete(pid);}}emit({kind:'background',scope:'actor',active:activeChildren.size+backgroundPids.size>0,count:activeChildren.size+backgroundPids.size});};
 if(actorMode)backgroundTimer=setInterval(observe,500);
 settled=()=>waitForNativeIdle(async()=>{observe();return !activeChildren.size&&!backgroundPids.size&&Date.now()-lastActivity>=600;});
 const update=(method,p)=>{
  lastActivity=Date.now();
  if(method==='opencode/session/child_update'&&!replaying&&p.rootSessionId===sessionId){
   const id=p.childSessionId;
   const job=descendants.get(id)??{text:'',title:p.title??'OpenCode',state:'running'};
   if(p.type==='status'){
    if(['created','running'].includes(p.status)){
     if(job.state!=='running'){job.text='';job.error=undefined;}
     job.state='running';delegated=true;activeChildren.add(id);
    }else{
     activeChildren.delete(id);
     job.state=p.status==='completed'?'succeeded':p.status==='interrupted'?'cancelled':'failed';
     job.error=p.error?.message;
    }
   }else if(p.update?.sessionUpdate==='agent_message_chunk'&&p.update.content?.type==='text'){
    job.text+=p.update.content.text;
   }
   if(p.title)job.title=p.title;
   descendants.set(id,job);
   if(job.callId&&p.type==='status'){
    const live=job.state==='running';
    tool(job.callId,'subagent',job.state,job.error??job.text,{input:job.input,summary:job.title,role:'OpenCode',task:job.title,childSessionId:id,
     ...(live?{stopControl:{taskId:id,executionId:job.callId}}:{})});
    if(!live)descendants.delete(id);
   }
   observe();
  }
  emit({kind:'native',executor:'opencode',method,params:p});
  if(method==='session/update'&&p.update?.sessionUpdate==='available_commands_update'&&Array.isArray(p.update.availableCommands)){
   availableCommands=p.update.availableCommands;
  }
  if(method!=='session/update'||replaying)return;
  const u=p.update??{};
  const compact=u._meta?.['opencode/compaction'];
  if(isCompact&&compact?.status==='failed')compactionFailure=compact.error?.message??'Native compaction failed';
  if(u.rawOutput?.metadata?.status==='running'&&u.rawOutput.metadata.pid)backgroundPids.add(u.rawOutput.metadata.pid);
  if(u.sessionUpdate==='agent_message_chunk'&&u.content?.type==='text')emit({kind:'text',text:u.content.text});
  if(u.sessionUpdate==='agent_thought_chunk'&&u.content?.type==='text')emit({kind:'reasoning',text:u.content.text});
  if(['tool_call','tool_call_update'].includes(u.sessionUpdate)){
   // The initial tool_call carries the real tool name; updates carry only the
   // human title. Report the name like the dsh/zcode runners do, so the service
   // can map the call; the title stays a display fallback.
   if(u.name)toolNames.set(u.toolCallId,u.name);
   if(u.title)toolTitles.set(u.toolCallId,u.title);
   if(u.rawInput!==undefined)toolInputs.set(u.toolCallId,u.rawInput);
   // ACP 的工具完成可能只表示子会话已启动。子会话的终态由 child_update 决定。
   const name=toolNames.get(u.toolCallId)??u.title??toolTitles.get(u.toolCallId)??u.kind??'native_tool';
   const input=u.rawInput??toolInputs.get(u.toolCallId);
   const terminal=['completed','failed','cancelled','denied'].includes(u.status);
   const rejected=terminal&&denied.delete(u.toolCallId);
   if(terminal){
    toolNames.delete(u.toolCallId);toolTitles.delete(u.toolCallId);toolInputs.delete(u.toolCallId);
   }
   const childId=name==='subagent'&&u.status==='completed'
     ?u.rawOutput?.metadata?.sessionID??JSON.stringify(u.content??[]).match(/sessionID:\s*(ses_[A-Za-z0-9_-]+)/)?.[1]:undefined;
   if(childId){
    // start 与 child_update 可颠倒。终态先到则消费已存结果，后到则按 ID 关联。
    const job=descendants.get(childId)??{text:'',title:input?.description??'OpenCode',state:'running'};
    delegated=true;
    job.callId=u.toolCallId;
    job.input={...input,childSessionId:childId};
    tool(job.callId,'subagent',job.state,job.error??job.text,{input:job.input,summary:job.title,role:'OpenCode',task:job.title,childSessionId:childId,
     ...(job.state==='running'&&activeChildren.has(childId)?{stopControl:{taskId:childId,executionId:job.callId}}:{})});
    if(job.state!=='running')descendants.delete(childId);
    else descendants.set(childId,job);
    return;
   }
   const output=u.content?.filter(v=>v.type==='content'&&v.content?.type==='text').map(v=>v.content.text).join('\n');
   // ACP reports successful delivery separately from the process outcome.
   // Use only the native numeric result, never parse the command's output.
   const exitCode=name==='shell'&&terminal?u.rawOutput?.metadata?.exit:undefined;
   const state=rejected?'denied':({completed:'succeeded',failed:'failed',cancelled:'cancelled',denied:'denied'})[u.status]??'running';
   const failed=state==='succeeded'&&Number.isInteger(exitCode)&&exitCode!==0;
   tool(u.toolCallId,name,failed?'failed':state,output||JSON.stringify(u.content??[]),
    {input,...(Number.isInteger(exitCode)?{exitCode}:{})});
  }
 };
 rpc=rpcProcess(child,update,async(method,p)=>{
  if(method==='session/request_permission'){
   const call=p.toolCall;
   const edit=call?.kind==='edit'||['write','edit','patch','apply_patch'].includes(call?.name);
   const blocked=(edit&&!await permittedEdit(runtime,call.rawInput,
    [...(call.locations??[]).map(l=>l.path),...(call.content??[]).filter(c=>c.type==='diff').map(c=>c.path)]))||
    ((windows||runtime.permission==='read-only'&&!manual||process.env.NATSUM_FILE_TOOLS_ONLY==='1')&&
     (call?.kind==='execute'||call?.name==='shell'));
   const opts=(p.options??[]).filter(o=>runtime.permission==='danger-full-access'||['allow_once','reject_once'].includes(o.kind)).map(o=>({id:o.optionId,label:o.name,kind:o.kind}));
   const decision=blocked||runtime.permission==='read-only'&&!manual&&!edit&&!readable(call)?'reject_once':'allow_once';
   const ask=manual||runtime.permission==='workspace-write'&&!edit||runtime.permission==='read-only'&&runtime.approvalPrompts;
   const selected=blocked||!ask||hostFileApproval(call?.name)
     ?p.options?.find(o=>o.kind===decision)?.optionId
     :await choosePermission({intent:{kind:'acp-permission'},id:p.toolCall?.toolCallId,name:p.toolCall?.name??p.toolCall?.title??'native_tool',summary:p.toolCall?.title,preview:p.toolCall,options:opts});
   if(p.toolCall?.toolCallId&&(!selected||p.options?.some(o=>o.optionId===selected&&o.kind.startsWith('reject'))))
    denied.add(p.toolCall.toolCallId);
   return selected?{outcome:{outcome:'selected',optionId:selected}}:{outcome:{outcome:'cancelled'}};
  }
  if(method==='elicitation/create')return askOpenCode(p);
  throw Error('Unsupported ACP client request: '+method);
 });
 await rpc.call('initialize',{protocolVersion:1,clientCapabilities:{fs:{readTextFile:false,writeTextFile:false},terminal:false,elicitation:{form:{}},_meta:{'opencode/child-session-updates':true}},clientInfo:{name:'Natsum',version:'0.2.0'}});
 // config.mcp above owns the MCP registry: session-level mcpServers would re-register the
 // same servers with the Code Mode default and hide them behind the execute tool.
 const opened=state.sessionId?await rpc.call('session/load',{sessionId:state.sessionId,cwd:runtime.workspace,mcpServers:[]}):await rpc.call('session/new',{cwd:runtime.workspace,mcpServers:[]});
 sessionId=state.sessionId??opened.sessionId;goals.bind(sessionId);await saveState(runtime,{sessionId});
 await rpc.call('session/set_config_option',{sessionId,configId:'model',value:'natsum/'+data.model});
 if(runtime.planMode)await rpc.call('session/set_config_option',{sessionId,configId:'mode',value:'plan'});
 else await rpc.call('session/set_config_option',{sessionId,configId:'mode',value:'build'});
 replaying=false;
 actorControls({cancel:()=>goals.active?goals.interrupt(()=>submit('/goal pause')):rpc.notify('session/cancel',{sessionId}),shutdown:()=>child.kill('SIGTERM'),request:async(method,params)=>{
  if(method==='natsum/goal/show')return goals.show();
  if(method==='natsum/goal/pause'||method==='natsum/goal/clear'){
   const result=await submit(method==='natsum/goal/pause'?'/goal pause':'/goal clear');
   if(result.stopReason!=='end_turn')throw Error('OpenCode 未完成目标操作');
   return goals.show();
  }
  if(method==='natsum/subagent/stop'){
   const {taskId,executionId}=params,job=descendants.get(taskId);
   if(!taskId||taskId===sessionId||!executionId||!activeChildren.has(taskId)||job?.state!=='running'||job.callId!==executionId||job.stopping)
    throw Error('子任务已结束或执行标识已失效');
   // session/cancel 仅适用于 ACP 自己提交的前台请求。close 会调用
   // 原生 session.interrupt 停止该子会话，不删除记录，也不取消父请求。
   job.stopping=true;
   try{await rpc.call('session/close',{sessionId:taskId});return {accepted:true};}
   catch(error){job.stopping=false;throw error;}
  }
  if(method==='natsum/steer'){
   if(!steerOwner||steerOwner!==params.requestId||!params.inputId||typeof params.text!=='string'||!params.text.trim())
    return {accepted:false,reasonCode:'noRunningTurn'};
   const result=await rpc.call('_session/steering',{sessionId,prompt:[{type:'text',text:params.text}]});
   if(result?.outcome==='injected')return {accepted:true,turnId:params.requestId};
   if(result?.outcome==='promptRequired')return {accepted:false,reasonCode:result.reason};
   throw Error('OpenCode 未确认引导结果');
  }
  if(method==='natsum/availableCommands')return availableCommands;
  if(method==='session/set_mode'||(method==='session/set_config_option'&&params.configId==='mode'&&
     (params.sessionId!==sessionId||params.value!==(runtime.planMode?'plan':'build'))))
   throw Error('请通过会话计划开关切换 OpenCode 模式');
  if(['initialize','session/new','session/load','session/prompt'].includes(method))throw Error('Use the owned native turn API for this operation');
  return rpc.call(method,params);
 }});
 for(const sig of ['SIGINT','SIGTERM'])process.once(sig,()=>{rpc.notify('session/cancel',{sessionId});setTimeout(()=>child.kill('SIGTERM'),1500).unref();});
 }
 if(runtime.operation==='initialize'||!admitActorTurn()){emit({kind:'done'});actorReady();continue;}
 const last=data.messages.at(-1).content;const text=last.trim().startsWith('/')?last:[instructions(data),prompt(data,!state.sessionId)].filter(Boolean).join('\n\n');
 const command=/^\/goal(?:\s+([\s\S]+))?$/.exec(last.trim());
 if(command&&!command[1]){
  const {goal}=await goals.show();
  emit({kind:'text',text:goal?[goal.objective,goal.reason].filter(Boolean).join('\n'):'当前没有目标'});
  emit({kind:'done'});actorReady();continue;
 }
 steerOwner=isCompact?undefined:data.requestId;
 const slash=/^\/(\S+)/.exec(text.trim())?.[1];
 const launching=slash&&!isCompact&&(!command||!/^["'“‘]?(pause|clear)["'”’]?$/i.test(command[1]));
 const result=await (launching?goals.run(()=>submit(text.trim(),data.nativeImages),slash):submit(text,data.nativeImages)).finally(()=>{steerOwner=undefined;});
 // The ACP prompt response carries the turn's token accounting; report it in the
 // same OpenAI-style totals the other kernels surface (cache reads/writes count
 // as prompt, reasoning as completion, matching the standalone bridge).
 const usage=result&&result.usage;if(usage){const prompt=(usage.inputTokens??0)+(usage.cachedReadTokens??0)+(usage.cachedWriteTokens??0),completion=(usage.outputTokens??0)+(usage.thoughtTokens??0);emit({kind:'usage',scope:'turn',usage:{prompt_tokens:prompt,completion_tokens:completion,cached_tokens:usage.cachedReadTokens??0,total_tokens:usage.totalTokens??prompt+completion}});}
 if(last.trim().startsWith('/compact'))emit({kind:'native',executor:'opencode',method:'session/prompt/result',params:result});
 if(compactionFailure)throw Error(compactionFailure);
 if(result.stopReason!=='end_turn')throw Error('Native turn stopped: '+result.stopReason);
 if(!actorMode||delegated)await settled();
 emit({kind:'done'});
 }catch(error){
  const detail=process.env.NATSUM_REQUIRE_SANDBOX==='1'?' (exit '+child?.exitCode+' '+startupDiagnostic+')':'';
  emit({kind:'error',message:'OpenCode ACP: '+error.message+detail});if(!actorMode){process.exitCode=1;break;}
 }
 actorReady();
 }
}finally{clearInterval(backgroundTimer);goals?.close();rpc?.close();child?.kill('SIGTERM');}
