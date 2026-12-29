// Public Pi CLI RPC, retaining AgentSession, native tools, extensions and compaction.
import {spawnGuarded as spawn} from '../native-runtime.mjs';
import {randomUUID} from 'node:crypto';
import {existsSync} from 'node:fs';
import {readFile,writeFile} from 'node:fs/promises';
import {delimiter} from 'node:path';
import {fileURLToPath} from 'node:url';
import {projectTrust} from './project-trust.mjs';
import {modelProtocol,requests,actorMode,actorControls,actorReady,admitActorTurn,emit,loadState,saveState,prompt,instructions,approve,tool,question,mcpServers,knowledgeReads} from '../native-runtime.mjs';
const candidates=[process.env.NATSUM_PI_CLI,fileURLToPath(new URL('./node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js',import.meta.url)),fileURLToPath(new URL('./node_modules/@earendil-works/pi-coding-agent/dist/cli.js',import.meta.url)),fileURLToPath(new URL('../../../../toolchains/node-tools/pi/node_modules/@earendil-works/pi-coding-agent/dist/cli.js',import.meta.url))].filter(Boolean);
let child,command,resolveEnd,rejectEnd,failure,compactionIssue,usageSequence=0,turnOwner,steerOwner,trust;
let actorPermission;
async function restartForTrustChange(){
 // 原生 Pi 要求重启才能应用 trust store。只重启本会话的空闲 RPC 子进程，
 // 保留原 sessionFile 和调用方的 actor，旧扩展不能继续驻留。
 const prior=child;
 if(prior.exitCode===null&&prior.signalCode===null){
  const ended=new Promise(resolve=>prior.once('exit',resolve));
  const timeout=setTimeout(()=>prior.kill('SIGTERM'),2500);
  const limit=setTimeout(()=>prior.kill('SIGKILL'),5000);
  try{prior.stdin.end();await ended;}finally{clearTimeout(timeout);clearTimeout(limit);}
 }
 child=undefined;
}
const toolArgs=new Map();
let extensionCall;
const inputTag='natsum-'+randomUUID()+':';
async function nativePrompt(data,fresh){
 const last=data.messages.at(-1).content;
 const commandName=/^\/([^\s]+)/.exec(last.trimStart())?.[1];
 if(!commandName)return prompt(data,fresh);
 const {commands}=await command('get_commands');
 const entry=commands.find(row=>row.name===commandName);
 if(!entry){
  if(commandName.startsWith('skill:'))throw Error('当前 Pi 工作区未启用此技能');
  return prompt(data,fresh);
 }
 // 扩展命令有独立的分发入口。模板和技能则需保持 / 在原生输入首位。
 if(entry.source==='extension'){
  extensionCall={name:commandName,notices:[],started:false};
  return last.trimStart();
 }
 const visible=prompt(data,fresh);
 if(visible===last)return last.trimStart();
 const context=visible.slice(0,-last.length).replace(/\n\nCurrent user request:\n$/,'');
 return inputTag+JSON.stringify({command:last.trimStart(),context});
}
// Native tool names are lowercase; Gloom families match case-insensitively but the
// summary must stay a short human label, never the whole argument dump.
const toolSummary=(name,args)=>{
 let value=args;
 if(typeof value==='string'){try{value=JSON.parse(value)}catch{value=null}}
 if(value&&typeof value==='object'){
  for(const key of ['path','file_path','filePath','command','pattern','query','dir']){
   const item=value[key];
   if(typeof item==='string'&&item.trim())return item.slice(0,320);
  }
 }
 return String(name);
};
try{
 for await(const data of requests()){
 try{
 const {runtime}=data;
 if(runtime.planMode)throw Error('Pi 不支持原生计划模式，请切换到支持计划模式的内核');
 const permission=['workspace-write','danger-full-access'].includes(runtime.permission)?runtime.permission:'read-only';
 // --tools 与 tool_call 的环境变量均在启动时固定。禁止旧进程接手新权限的回合。
 const manual=permission==='read-only'&&runtime.manualApproval===true&&!runtime.parentWorkflowSession;
 const requestedPermission=JSON.stringify([permission,!!runtime.approvalPrompts,manual]);
 if(child&&actorPermission!==requestedPermission)throw Error('Pi 权限已变更，请重新连接本会话');
 const state=await loadState(runtime),cli=candidates.find(existsSync);failure=undefined;
 if(!cli)throw Error('Pi coding-agent CLI is unavailable; set NATSUM_PI_CLI');
 const nextTrust=await projectTrust(cli,data);
 if(child&&trust.enabled!==nextTrust.enabled)await restartForTrustChange();
 trust=nextTrust;
 const ended=new Promise((resolve,reject)=>{resolveEnd=resolve;rejectEnd=reject;});ended.catch(()=>{});
 if(!child){
 actorPermission=requestedPermission;
 const protocol=modelProtocol(runtime,{supported:['openai-chat-completions','openai-responses','anthropic-messages','google-generative-ai']}),base=protocol.piBaseURL;
 const model={id:data.model,name:data.model,reasoning:!!data.reasoning_effort,thinkingLevelMap:{xhigh:'xhigh',max:'max'},input:(data.limits?.supportsImage||runtime.modelConfig?.properties?.inputFormat?.supportsImage)?['text','image']:['text'],contextWindow:data.limits?.contextWindow??262144,maxTokens:data.max_tokens??data.limits?.maxOutputTokens??65536,compat:{supportsReasoningEffort:true,supportsUsageInStreaming:true,maxTokensField:'max_tokens'}};
 await writeFile(runtime.profile+'/models.json',JSON.stringify({providers:{natsum:{baseUrl:base,api:protocol.piApi,apiKey:'$NATSUM_OPENAI_API_KEY',models:[model]}}}),{mode:0o600});
 const platform=process.platform+'-'+process.arch;
 if(process.platform==='win32'){
  // The native shell resolver otherwise executes "where" and can pick
  // System32's WSL launcher. Respect valid explicitly configured shells.
  const bash=fileURLToPath(new URL('../../runtime/deps/git/usr/bin/bash.exe',import.meta.url));
  if(existsSync(bash)){
   const path=runtime.profile+'/settings.json';
   const settings=await readFile(path,'utf8').then(JSON.parse,error=>{if(error.code==='ENOENT')return {};throw error;});
   if(!settings.shellPath||!existsSync(settings.shellPath))
    await writeFile(path,JSON.stringify({...settings,shellPath:bash}),{mode:0o600});
  }
 }
 const tools=fileURLToPath(new URL('../../runtime/deps/file-tools/'+platform,import.meta.url));
 // 联网搜索去 MCP 化：web_search/web_fetch 由 pi-web 扩展经 pi.registerTool 原生注册
 // （内核原生工具，不再经过 natsum_web MCP 服务）；natsum_host 内核工具通道保留。
 // Pi's per-server request timeout is in seconds. Keep other servers' defaults.
 const servers=Object.entries(mcpServers()).filter(([name])=>name!=='natsum_web')
  .map(([name,s])=>[name,{url:s.url,exposure:'direct',...(name==='natsum_host'?{timeout:180}:{})}]);
 await writeFile(runtime.profile+'/mcp.json',JSON.stringify({mcpServers:Object.fromEntries(servers)}),{mode:0o600});
 const args=[cli,'--mode','rpc','--agent-dir',runtime.profile,'--provider','natsum','--model',data.model,'--offline',...trust.flags(),'--session-dir',runtime.profile+'/sessions','--extension',fileURLToPath(new URL('./permission-extension.ts',import.meta.url)),'--extension',fileURLToPath(new URL('../natsum-mcp/pi-web/extension.ts',import.meta.url))];
 if(process.env.NATSUM_AUX_MODEL||data.limits?.backendContextWindow)args.push('--extension',fileURLToPath(new URL('./compaction-extension.ts',import.meta.url)));
 if(data.reasoning_effort)args.push('--thinking',data.reasoning_effort);
 if(state.sessionFile)args.push('--session',state.sessionFile);
 const confinedWindows=process.platform==='win32'&&!!process.env.NATSUM_WINDOWS_SANDBOX_PREFIX&&
   process.env.NATSUM_WORKSPACE_SANDBOX==='1';
 const guidance=[instructions(data),confinedWindows&&
   'On this Windows workspace the bash tool runs non-interactive Windows PowerShell without profiles. Use PowerShell syntax and the dedicated file tools.'].filter(Boolean).join('\n');
 if(guidance)args.push('--append-system-prompt',guidance);
 if(permission==='read-only'&&!manual)args.push('--tools',['read','grep','find','ls','web_search','web_fetch',...knowledgeReads.map(t=>'mcp__natsum_host__'+t)].join(','));
 else if(process.env.NATSUM_FILE_TOOLS_ONLY==='1')args.push('--tools','+edit,+write,-bash');
 // Pi 会从历史声明恢复工具集。移除只读白名单不会自动恢复写入工具。
 // 用原生增量选项补回内置工具，保留插件和 MCP 的动态注册。
 else if(state.sessionFile)args.push('--tools','+bash,+edit,+write');
 child=spawn(process.execPath,args,{cwd:runtime.workspace,env:{...process.env,PATH:tools+delimiter+process.env.PATH,HOME:runtime.profile,PI_CODING_AGENT_DIR:runtime.profile,
  ...(confinedWindows?{NATSUM_SANDBOX_SHELL_OWNER:'pi'}:{}),
  NATSUM_MODEL_API:protocol.piApi,NATSUM_MODEL_BASE_URL:base,NATSUM_PI_INPUT_TAG:inputTag,NATSUM_PERMISSION:permission,NATSUM_MANUAL_APPROVAL:manual?'1':'0',
  NATSUM_WORKSPACE:runtime.workspace,NATSUM_APPROVAL_PROMPTS:runtime.approvalPrompts?'1':'0',NATSUM_MAIN_REQUEST_CONTEXT_TOKENS:String(data.limits?.backendContextWindow??data.limits?.contextWindow??262144),PI_SKIP_VERSION_CHECK:'1'},stdio:['pipe','pipe','pipe']});child.stderr.resume();
 let sequence=0,buffer='';
 const pending=new Map();
 let stopped;
 const send=v=>{if(!stopped&&child.stdin.writable)child.stdin.write(JSON.stringify(v)+'\n');};
 command=(type,fields={})=>new Promise((resolve,reject)=>{
  if(stopped||!child.stdin.writable)return reject(stopped??Error('Pi input stream ended'));
  const id=String(++sequence);pending.set(id,{resolve,reject});send({...fields,id,type});
 });
 const respond=async f=>{
  const result={type:'extension_ui_response',id:f.id};
  try{
   if(f.method==='confirm')result.confirmed=await approve({id:f.id,name:f.title,summary:f.title,preview:f.message});
   else{
    const answer=await question([{id:'answer',question:f.title??f.method,detail:f.placeholder??f.prefill,
     options:f.options?.map(o=>({id:o,label:o})),allowFreeText:f.method!=='select'}],f);
    if(answer.cancelled)result.cancelled=true;else result.value=answer.answers.answer;
   }
  }catch{result.cancelled=true;}
  send(result);
 };
 child.stdout.setEncoding('utf8');
 child.stdout.on('data',chunk=>{buffer+=chunk;let index;while((index=buffer.indexOf('\n'))>=0){const line=buffer.slice(0,index);buffer=buffer.slice(index+1);if(!line.trim())continue;let f;try{f=JSON.parse(line);}catch{continue;}
  if(f.type==='response'){const p=pending.get(f.id);if(p){pending.delete(f.id);f.success?p.resolve(f.data):p.reject(Error(f.error));}continue;}
  if(f.type==='compaction_start')compactionIssue=undefined;
  // Pi 的扩展协议用 cancel:true 保留原始对话。摘要失败和用户主动取消
  // 都会触发 aborted，只有扩展明确发出失败通知时才标记为 failed。
  if(f.type==='extension_ui_request'&&f.method==='notify'&&f.notifyType==='warning'){
   if(f.message?.startsWith('摘要达到输出上限'))f.message=compactionIssue='摘要达到输出上限，原始对话已保留。';
   if(f.message?.startsWith('专用 Qwen 压缩未完成'))f.message=compactionIssue='本机摘要服务压缩失败，原始对话已保留。';
  }
  const failed=f.type==='compaction_end'&&f.aborted&&compactionIssue;
  emit({kind:'native',executor:'pi',event:f,...(failed?{operation:'compact',result:{status:'failed'},message:compactionIssue}:{})});
  if(f.type==='agent_start'){
   steerOwner=turnOwner;
   if(extensionCall)extensionCall.started=true;
  }
  if(extensionCall){
   if(f.type==='extension_error'&&f.event==='command')extensionCall.error=f.error;
   if(f.type==='extension_ui_request'&&f.method==='notify'&&f.message){
    if(f.notifyType==='error')extensionCall.error=f.message;
    else extensionCall.notices.push(f.message);
   }
   if(f.type==='message_end'&&f.message?.role==='custom'&&f.message.display){
    const content=f.message.content;
    const text=Array.isArray(content)?content.filter(x=>x.type==='text').map(x=>x.text).join('\n'):content;
    if(typeof text==='string'&&text)extensionCall.notices.push(text);
   }
  }
  if(f.type==='agent_end'||f.type==='agent_settled')steerOwner=undefined;
  if(f.type==='message_update'){const u=f.assistantMessageEvent??{};if(u.type==='text_delta')emit({kind:'text',text:u.delta});if(u.type==='thinking_delta')emit({kind:'reasoning',text:u.delta});}
  if(f.type==='tool_execution_start'){toolArgs.set(f.toolCallId,f.args);tool(f.toolCallId,f.toolName,'running','',{input:f.args,summary:toolSummary(f.toolName,f.args)});}
  if(f.type==='tool_execution_end'){
   const args=toolArgs.get(f.toolCallId)??f.args;toolArgs.delete(f.toolCallId);
   const text=f.result?.content?.filter(v=>v.type==='text').map(v=>v.text).join('\n');
   tool(f.toolCallId,f.toolName,f.isError?'failed':'succeeded',text||JSON.stringify(f.result),{input:args,summary:toolSummary(f.toolName,args)});
  }
  if(f.type==='message_end'&&f.message?.role==='assistant'){
   const m=f.message,u=m.usage;
   if(u)emit({kind:'usage',scope:'model-call',callId:m.id??'pi-call:'+String(++usageSequence),usage:{prompt_tokens:(u.input??0)+(u.cacheRead??0)+(u.cacheWrite??0),completion_tokens:u.output,cached_tokens:u.cacheRead,total_tokens:u.totalTokens}});
   failure=['error','aborted'].includes(m.stopReason)?m.errorMessage??m.stopReason:undefined;
  }
  if(f.type==='auto_retry_end'&&f.success)failure=undefined;
  // agent_end 之后 Pi 仍可能重试、自动压缩和提交后续消息。
  if(f.type==='agent_settled'){if(f.aborted||failure)rejectEnd(Error(failure??'Pi aborted'));else resolveEnd();}
  if(f.type==='extension_ui_request'&&['confirm','select','input','editor'].includes(f.method))void respond(f);
 }});
 const stop=error=>{stopped??=error;for(const p of pending.values())p.reject(stopped);pending.clear();rejectEnd(stopped);};
 child.stdin.once('error',stop);child.once('error',stop);child.once('exit',code=>stop(Error('Pi exited '+code)));
 actorControls({cancel:()=>command('abort'),shutdown:()=>child.stdin.end(),request:async(method,params)=>{
  if(method==='natsum/steer'){
   if(!steerOwner||steerOwner!==params.requestId||!params.inputId||typeof params.text!=='string'||!params.text.trim())
    return {accepted:false,reasonCode:'noRunningTurn'};
   const result=await command('steer',{message:params.text});
   return {accepted:true,turnId:params.requestId,disposition:result?.disposition};
  }
  if(['prompt','steer','follow_up','compact'].includes(method))throw Error('Use the owned native turn API for this operation');
  if(method==='get_commands')return trust.commands(await command(method),params);
  return command(method,params);
 }});
 for(const sig of ['SIGTERM','SIGINT'])process.once(sig,()=>{void command('abort').finally(()=>child.stdin.end());});
 }
 const native=await command('get_state');await saveState(runtime,{sessionId:native.sessionId,sessionFile:native.sessionFile});
 if(runtime.operation==='initialize'||!admitActorTurn()){emit({kind:'done'});actorReady();continue;}
 const compact=/^\/compact(?:\s+([\s\S]*))?$/.exec(data.messages.at(-1).content.trim());
 if(trust.reply){
  emit({kind:'native',executor:'pi',operation:'localCommand',result:{controlOnly:true}});
  emit({kind:'text',text:trust.reply});
 }else if(compact){
  compactionIssue=undefined;
  try{
   const result=await command('compact',{customInstructions:compact[1]});
   emit({kind:'native',executor:'pi',operation:'compact',event:{reason:'manual'},result:{...result,status:'success'}});
   emit({kind:'text',text:'Pi 原生上下文压缩已完成。'});
  }catch(error){
   if(compactionIssue)throw Error(compactionIssue);
   if(!/^Nothing to compact(?: \(session too small\))?$/i.test(error.message))throw error;
   emit({kind:'native',executor:'pi',operation:'compact',event:{reason:'manual'},result:{status:'noop'}});
  }
 }
 else {
 turnOwner=data.requestId;
 try{
  const result=await command('prompt',{message:await nativePrompt(data,!state.sessionFile),...(data.nativeImages?.length?{images:data.nativeImages}:{})});
  if(result?.disposition!=='handled')await ended;
  else{
   // handled 只表示命令处理函数返回。扩展仍可通过 triggerTurn 在同一
   // 原生会话启动真实工具和模型请求，必须等 agent_settled 才能交还控制。
   const status=await command('get_state');
   if(status.isStreaming||extensionCall?.started)await ended;
   else if(extensionCall){
    emit({kind:'native',executor:'pi',operation:'localCommand',result:{controlOnly:true}});
    if(!extensionCall.error&&extensionCall.notices.length)
     emit({kind:'text',text:extensionCall.notices.join('\n')});
   }
   if(extensionCall?.error)throw Error(extensionCall.error);
  }
 }finally{steerOwner=turnOwner=extensionCall=undefined;}
 }
 const final=await command('get_state');await saveState(runtime,{sessionId:final.sessionId,sessionFile:final.sessionFile});emit({kind:'done'});if(!actorMode)child.stdin.end();
 }catch(error){emit({kind:'error',message:'Pi RPC: '+error.message});if(!actorMode){process.exitCode=1;break;}}
 actorReady();
 }
}finally{child?.stdin.end();child?.kill('SIGTERM');}
