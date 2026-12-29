import {observePermissionMode,sdkPermissions,windowsShell} from './permissions.mjs';
import {ClaudeToolCalls} from './tool-calls.mjs';
// Official Claude Agent SDK: native tools, persisted sessions, compaction and approval callbacks.
import {query} from '@anthropic-ai/claude-agent-sdk';
import {fileURLToPath} from 'node:url';
import {ccSwitchTarget,ccSwitchProfile} from '../native-cc-switch.mjs';
import {requests,emit,loadState,saveState,claudePrompt,instructions,mcpServers,nativeStatus,actorMode,auxiliaryPhase} from '../native-runtime.mjs';
if(actorMode){await import('./resident.mjs');}else{
let session,settleTimer,finishInput,shell;
const turns=requests();
const calls=new ClaudeToolCalls();
try{
 const {value:data}=await turns.next(),{runtime}=data,previous=await loadState(runtime);
 if(previous.draft)delete previous.sessionId;
 // cc-switch: the persisted provider target decides where this kernel sends model traffic.
 const cc=ccSwitchTarget('claude');
 let providerEnv={};
 if(cc.mode==='relay'){
  const base=process.env.NATSUM_OPENAI_BASE_URL,key=process.env.NATSUM_OPENAI_API_KEY;
  if(!/^http:\/\/127\.0\.0\.1:\d+\/v1$/.test(base)||!key)throw Error('Invalid relay');
  providerEnv={ANTHROPIC_BASE_URL:base.slice(0,-3),ANTHROPIC_API_KEY:key};
  ccSwitchProfile('claude',runtime.profile,cc,providerEnv.ANTHROPIC_BASE_URL,key);
 }else if(cc.mode==='custom'){
  if(!/^https?:\/\//.test(cc.baseUrl))throw Error('Invalid cc-switch provider');
  providerEnv={ANTHROPIC_BASE_URL:cc.baseUrl,...(cc.apiKey?{ANTHROPIC_AUTH_TOKEN:cc.apiKey,ANTHROPIC_API_KEY:cc.apiKey}:{})};
  ccSwitchProfile('claude',runtime.profile,cc,cc.baseUrl,cc.apiKey);
 }else{
  // Built-in official: no base/key override; the CLI authenticates on its own.
  ccSwitchProfile('claude',runtime.profile,cc);
 }
 const controller=new AbortController();for(const sig of ['SIGTERM','SIGINT'])process.once(sig,()=>controller.abort());
 const options={pathToClaudeCodeExecutable:fileURLToPath(new URL(`./node_modules/@anthropic-ai/claude-agent-sdk-${process.platform}-${process.arch}/claude${process.platform==='win32'?'.exe':''}`,import.meta.url)),
  cwd:runtime.workspace,settingSources:['project','local'],persistSession:true,...(previous.sessionId?{resume:previous.sessionId}:{}),
  mcpServers:mcpServers('claude'),...sdkPermissions(runtime,data.nativeHooks),
  model:data.model,...(data.reasoning_effort?{effort:data.reasoning_effort}:{}),
  hooks:{PreCompact:[{hooks:[async()=>{await auxiliaryPhase(true);return {}; }]}],PostCompact:[{hooks:[async()=>{await auxiliaryPhase(false);return {}; }]}]},
  systemPrompt:{type:'preset',preset:'claude_code',...(instructions(data)?{append:instructions(data)}:{})},
  enableFileCheckpointing:true,includePartialMessages:true,abortController:controller,
  env:{...process.env,...providerEnv,CLAUDE_CONFIG_DIR:runtime.profile,
   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:'1',DISABLE_AUTOUPDATER:'1',DISABLE_TELEMETRY:'1',DISABLE_ERROR_REPORTING:'1',
   ANTHROPIC_MODEL:data.model,ANTHROPIC_SMALL_FAST_MODEL:data.model,CLAUDE_CODE_MAX_OUTPUT_TOKENS:String(data.max_tokens??data.limits?.maxOutputTokens??65536),CLAUDE_CODE_MAX_CONTEXT_TOKENS:String(data.limits?.contextWindow??262144)},
 };
 let completed=false,answered=false,lastActivity=Date.now(),checking=false;
 const background=new Map(),handedOff=new Set();
 shell=await windowsShell(options,runtime,background,handedOff);
 const inputEnded=new Promise(resolve=>{finishInput=resolve;});
 async function* nativeInput(){
  yield {type:'user',session_id:previous.sessionId??'',parent_tool_use_id:null,message:{role:'user',content:claudePrompt(data,previous.draft||!previous.sessionId)}};
  await inputEnded;
 }
 session=query({prompt:nativeInput(),options});
 settleTimer=setInterval(async()=>{
  if(checking||!completed||background.size||shell?.jobs.size||Date.now()-lastActivity<600)return;
  checking=true;
  try{const status=await nativeStatus();if(!(status.modelActive>0)&&!background.size&&Date.now()-lastActivity>=600)finishInput();}catch{}finally{checking=false;}
 },100);
 for await(const m of session){
  observePermissionMode(runtime,m);
  lastActivity=Date.now();
  if(m.type==='system'&&m.subtype==='background_tasks_changed'){
   background.clear();for(const task of m.tasks??[])if(!task.ambient)background.set(task.task_id,task);
  }
  if(m.type==='system'&&m.subtype==='task_started')background.set(m.task_id,m);
  if(m.type==='system'&&m.subtype==='task_notification')background.delete(m.task_id);
  if(m.type==='system'&&m.subtype==='status'&&m.status==='requesting')completed=false;
  if(m.type==='system'&&m.subtype==='local_command_output'&&m.content){emit({kind:'text',text:m.content});answered=true;}
  if(m.session_id&&m.session_id!==previous.sessionId){previous.sessionId=m.session_id;await saveState(runtime,{sessionId:m.session_id});}
  if(!m.parent_tool_use_id&&m.type==='stream_event'&&m.event?.type==='content_block_delta'){
   const d=m.event.delta;if(d.type==='text_delta'&&d.text){emit({kind:'text',text:d.text});answered=true;}
   if(d.type==='thinking_delta'&&d.thinking)emit({kind:'reasoning',text:d.thinking});
  }
  calls.observe(m,handedOff);
  if(m.type==='result'){
   if(m.subtype!=='success'||m.is_error)throw Error(m.errors?.join('; ')??m.subtype);
   if(!answered&&m.result)emit({kind:'text',text:m.result});
   const u=m.usage;if(u)emit({kind:'usage',scope:'turn',callId:m.uuid??m.session_id,usage:{prompt_tokens:u.input_tokens+(u.cache_read_input_tokens??0)+(u.cache_creation_input_tokens??0),completion_tokens:u.output_tokens,cached_tokens:u.cache_read_input_tokens}});
   completed=true;
  }
  emit({kind:'native',executor:'claude',event:m});
 }
 if(!completed)throw Error('Incomplete native session');emit({kind:'done'});
}catch(error){emit({kind:'error',message:'Claude Agent SDK: '+error.message});process.exitCode=1;}
finally{clearInterval(settleTimer);shell?.close();finishInput?.();session?.close?.();await turns.return();}

}
