// Native ACP client. OpenCode retains tools, permission prompts and persisted sessions.
import {spawn} from 'node:child_process';
import {realpathSync} from 'node:fs';
import {isAbsolute,relative,resolve,sep} from 'node:path';

// ACP distinguishes an ordinary workspace read from an unrestricted permission.
// Never infer permission from a display title or persist an "always" grant.
function localRead(call,workspace){
 if(call?.name!=='read'||call.kind!=='read')return false;
 const target=call.rawInput?.filePath??call.rawInput?.path;
 if(typeof target!=='string'||!target)return false;
 try{
  const root=realpathSync(workspace);
  return [target,...(call.locations??[]).map(l=>l.path)].every(path=>{
   const rel=relative(root,realpathSync(resolve(workspace,path)));
   return !isAbsolute(rel)&&rel!=='..'&&!rel.startsWith('..'+sep);
  });
 }catch{return false;}
}
import {fileURLToPath} from 'node:url';
import {modelProtocol,requests,actorMode,actorControls,actorReady,emit,loadState,saveState,prompt,instructions,approve,tool,rpcProcess,question,choosePermission,elicit,mcpServers,waitForNativeIdle} from '../native-runtime.mjs';
let child,rpc,sessionId,backgroundTimer,settled,compactionFailure,isCompact=false;
const descendants=new Map();
let delegated=false;
try{
 for await(const data of requests()){
 try{
 const {runtime}=data,state=await loadState(runtime);isCompact=/^\/compact(?:\s|$)/.test(data.messages.at(-1).content.trim());compactionFailure=undefined;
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
 if(runtime.teamEnabled===false)config.permissions.push({action:'task',resource:'*',effect:'deny'});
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
 if(endpoints.length)config.mcp={servers:Object.fromEntries(endpoints.map(([name,server])=>[name,{type:'remote',url:server.url,oauth:false,codemode:false,protocol:'legacy',timeout:{startup:12000,execution:180000}}]))};
 const binary=process.env.NATSUM_OPENCODE_BINARY??fileURLToPath(new URL('../../runtime/deps/opencode/opencode',import.meta.url));
 child=spawn(binary,['acp'],{cwd:runtime.workspace,env:{...process.env,HOME:runtime.profile,XDG_CONFIG_HOME:runtime.profile+'/config',XDG_DATA_HOME:runtime.profile+'/data',XDG_STATE_HOME:runtime.profile+'/state',XDG_CACHE_HOME:runtime.profile+'/cache',OPENCODE_CONFIG_CONTENT:JSON.stringify(config),OPENCODE_DISABLE_AUTOUPDATE:'1',OPENCODE_DISABLE_MODELS_FETCH:'1',OPENCODE_DISABLE_FREE_MODELS:'1'},stdio:['pipe','pipe','pipe']});child.stderr.resume();
 let replaying=true,lastActivity=Date.now();
 const activeChildren=new Set(),backgroundPids=new Set(),toolNames=new Map(),toolTitles=new Map(),toolInputs=new Map();
 const observe=()=>{for(const pid of backgroundPids){try{process.kill(pid,0);}catch(error){if(error.code==='ESRCH')backgroundPids.delete(pid);}}emit({kind:'background',scope:'actor',active:activeChildren.size+backgroundPids.size>0,count:activeChildren.size+backgroundPids.size});};
 if(actorMode)backgroundTimer=setInterval(observe,500);
 settled=()=>waitForNativeIdle(async()=>{observe();return !activeChildren.size&&!backgroundPids.size&&Date.now()-lastActivity>=600;});
 rpc=rpcProcess(child,(method,p)=>{
  lastActivity=Date.now();
  if(method==='opencode/session/child_update'&&!replaying&&p.rootSessionId===sessionId){
   const id=p.childSessionId;
   const job=descendants.get(id)??{text:'',title:p.title??'OpenCode',state:'running'};
   if(p.type==='status'){
    if(['created','running'].includes(p.status)){
     delegated=true;activeChildren.add(id);
    }else{
     activeChildren.delete(id);
     job.state=p.status==='completed'?'succeeded':p.status==='interrupted'?'cancelled':'failed';
     job.error=p.error?.message;
    }
   }else if(p.update?.sessionUpdate==='agent_message_chunk'&&p.update.content?.type==='text'){
    job.text+=p.update.content.text;
   }
   descendants.set(id,job);
   if(job.callId&&job.state!=='running'){
    tool(job.callId,'subagent',job.state,job.error??job.text,{input:job.input,summary:job.title,role:'OpenCode',task:job.title});
    descendants.delete(id);
   }
   observe();
  }
  emit({kind:'native',executor:'opencode',method,params:p});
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
   const childId=toolNames.get(u.toolCallId)==='subagent'&&u.status==='completed'
     ?JSON.stringify(u.content??[]).match(/sessionID:\s*(ses_[A-Za-z0-9_-]+)/)?.[1]:undefined;
   if(childId){
    const job=descendants.get(childId);
    if(job){
     delegated=true;
     job.callId=u.toolCallId;
     job.input={...toolInputs.get(u.toolCallId),childSessionId:childId};
     tool(job.callId,'subagent',job.state,job.error??job.text,{input:job.input,summary:job.title,role:'OpenCode',task:job.title});
     if(job.state!=='running')descendants.delete(childId);
     return;
    }
   }
   tool(u.toolCallId,toolNames.get(u.toolCallId)??u.title??toolTitles.get(u.toolCallId)??u.kind??'native_tool',u.status==='completed'?'succeeded':u.status==='failed'?'failed':'running',JSON.stringify(u.content??[]),{input:u.rawInput??toolInputs.get(u.toolCallId)});
  }
 },async(method,p)=>{
  if(method==='session/request_permission'){
   const opts=(p.options??[]).map(o=>({id:o.optionId,label:o.name}));
   // DSH-style: without the approvalPrompts preference the permission mode is the
   // policy, so an in-policy request is answered silently instead of popping a dialog.
   const decision=runtime.permission==='read-only'&&!localRead(p.toolCall,runtime.workspace)?'reject_once':'allow_once';
   const selected=!runtime.approvalPrompts
     ?p.options?.find(o=>o.kind===decision)?.optionId
     :await choosePermission({id:p.toolCall?.toolCallId,name:p.toolCall?.name??p.toolCall?.title??'native_tool',summary:p.toolCall?.title,preview:p.toolCall,options:opts});
   return selected?{outcome:{outcome:'selected',optionId:selected}}:{outcome:{outcome:'cancelled'}};
  }
  if(method==='elicitation/create')return elicit(p.message,p.requestedSchema,p);
  throw Error('Unsupported ACP client request: '+method);
 });
 await rpc.call('initialize',{protocolVersion:1,clientCapabilities:{fs:{readTextFile:false,writeTextFile:false},terminal:false,elicitation:{form:{}},_meta:{'opencode/child-session-updates':true}},clientInfo:{name:'Natsum',version:'0.2.0'}});
 // config.mcp above owns the MCP registry: session-level mcpServers would re-register the
 // same servers with the Code Mode default and hide them behind the execute tool.
 const opened=state.sessionId?await rpc.call('session/load',{sessionId:state.sessionId,cwd:runtime.workspace,mcpServers:[]}):await rpc.call('session/new',{cwd:runtime.workspace,mcpServers:[]});
 sessionId=state.sessionId??opened.sessionId;await saveState(runtime,{sessionId});
 await rpc.call('session/set_config_option',{sessionId,configId:'model',value:'natsum/'+data.model});
 if(runtime.planMode||runtime.permission==='read-only')await rpc.call('session/set_config_option',{sessionId,configId:'mode',value:'plan'});
 else await rpc.call('session/set_config_option',{sessionId,configId:'mode',value:'build'});
 replaying=false;
 actorControls({cancel:()=>rpc.notify('session/cancel',{sessionId}),shutdown:()=>child.kill('SIGTERM'),request:(method,params)=>{
  if(['initialize','session/new','session/load','session/prompt'].includes(method))throw Error('Use the owned native turn API for this operation');
  return rpc.call(method,params);
 }});
 for(const sig of ['SIGINT','SIGTERM'])process.once(sig,()=>{rpc.notify('session/cancel',{sessionId});setTimeout(()=>child.kill('SIGTERM'),1500).unref();});
 }
 if(runtime.operation==='initialize'){emit({kind:'done'});actorReady();continue;}
 const last=data.messages.at(-1).content;const text=last.trim().startsWith('/')?last:[instructions(data),prompt(data,!state.sessionId)].filter(Boolean).join('\n\n');
 const result=await rpc.call('session/prompt',{sessionId,prompt:[{type:'text',text}]});
 // The ACP prompt response carries the turn's token accounting; report it in the
 // same OpenAI-style totals the other kernels surface (cache reads/writes count
 // as prompt, reasoning as completion, matching the standalone bridge).
 const usage=result&&result.usage;if(usage){const prompt=(usage.inputTokens??0)+(usage.cachedReadTokens??0)+(usage.cachedWriteTokens??0),completion=(usage.outputTokens??0)+(usage.thoughtTokens??0);emit({kind:'usage',usage:{prompt_tokens:prompt,completion_tokens:completion,total_tokens:usage.totalTokens??prompt+completion}});}
 if(last.trim().startsWith('/compact'))emit({kind:'native',executor:'opencode',method:'session/prompt/result',params:result});
 if(compactionFailure)throw Error(compactionFailure);
 if(result.stopReason!=='end_turn')throw Error('Native turn stopped: '+result.stopReason);
 if(!actorMode||delegated)await settled();
 emit({kind:'done'});
 }catch(error){emit({kind:'error',message:'OpenCode ACP: '+error.message});if(!actorMode){process.exitCode=1;break;}}
 actorReady();
 }
}finally{clearInterval(backgroundTimer);rpc?.close();child?.kill('SIGTERM');}
