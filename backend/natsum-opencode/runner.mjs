// Native ACP client. OpenCode retains tools, permission prompts and persisted sessions.
import {spawn} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {modelProtocol,requests,actorMode,actorControls,actorReady,emit,loadState,saveState,prompt,instructions,approve,tool,rpcProcess,question,choosePermission,elicit,mcpServers,waitForNativeIdle} from '../native-runtime.mjs';
let child,rpc,sessionId,backgroundTimer,settled,compactionFailure,isCompact=false;
try{
 for await(const data of requests()){
 try{
 const {runtime}=data,state=await loadState(runtime);isCompact=/^\/compact(?:\s|$)/.test(data.messages.at(-1).content.trim());compactionFailure=undefined;
 if(!child){
 const protocol=modelProtocol(runtime,{supported:['openai-chat-completions','openai-responses','anthropic-messages','google-generative-ai','google-interactions']}),base=protocol.baseURL,key=process.env.NATSUM_OPENAI_API_KEY;
 const providerPackage={'openai-chat-completions':'openai-compatible','openai-responses':'openai-compatible/responses','anthropic-messages':'anthropic','google-generative-ai':'google','google-interactions':'google/interactions'}[protocol.api];
 if(!/^http:\/\/127\.0\.0\.1:\d+\/v1(?:beta)?$/.test(base)||!key)throw Error('Invalid relay');
 const model={name:data.model,capabilities:{tools:true},body:{...(data.reasoning_effort?{reasoning_effort:data.reasoning_effort}:{}),...(data.max_tokens?{max_tokens:data.max_tokens}:{})},limit:{context:data.limits?.contextWindow??262144,output:data.max_tokens??data.limits?.maxOutputTokens??65536}};
 const config={update:'disable',share:'disabled',providers:{natsum:{name:'Natsum',env:['NATSUM_OPENAI_API_KEY'],package:'@opencode/ai/providers/'+providerPackage,settings:{baseURL:base,apiKey:key},models:{[data.model]:model}}},permissions:[{action:'*',resource:'*',effect:runtime.permission==='danger-full-access'?'allow':'ask'}]};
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
 const binary=process.env.NATSUM_OPENCODE_BINARY??fileURLToPath(new URL('../../runtime/deps/opencode/opencode',import.meta.url));
 child=spawn(binary,['acp'],{cwd:runtime.workspace,env:{...process.env,HOME:runtime.profile,XDG_CONFIG_HOME:runtime.profile+'/config',XDG_DATA_HOME:runtime.profile+'/data',XDG_STATE_HOME:runtime.profile+'/state',XDG_CACHE_HOME:runtime.profile+'/cache',OPENCODE_CONFIG_CONTENT:JSON.stringify(config),OPENCODE_DISABLE_AUTOUPDATE:'1',OPENCODE_DISABLE_MODELS_FETCH:'1',OPENCODE_DISABLE_FREE_MODELS:'1'},stdio:['pipe','pipe','pipe']});child.stderr.resume();
 let replaying=true,lastActivity=Date.now();
 const activeChildren=new Set(),backgroundPids=new Set();
 const observe=()=>{for(const pid of backgroundPids){try{process.kill(pid,0);}catch(error){if(error.code==='ESRCH')backgroundPids.delete(pid);}}emit({kind:'background',scope:'actor',active:activeChildren.size+backgroundPids.size>0,count:activeChildren.size+backgroundPids.size});};
 if(actorMode)backgroundTimer=setInterval(observe,500);
 settled=()=>waitForNativeIdle(async()=>{observe();return !activeChildren.size&&!backgroundPids.size&&Date.now()-lastActivity>=600;});
 rpc=rpcProcess(child,(method,p)=>{
  lastActivity=Date.now();
  if(method==='opencode/session/child_update'&&p.type==='status'){
   if(['created','running'].includes(p.status))activeChildren.add(p.childSessionId);else activeChildren.delete(p.childSessionId);
  }
  emit({kind:'native',executor:'opencode',method,params:p});
  if(method!=='session/update'||replaying)return;
  const u=p.update??{};
  const compact=u._meta?.['opencode/compaction'];
  if(isCompact&&compact?.status==='failed')compactionFailure=compact.error?.message??'Native compaction failed';
  if(u.rawOutput?.metadata?.status==='running'&&u.rawOutput.metadata.pid)backgroundPids.add(u.rawOutput.metadata.pid);
  if(u.sessionUpdate==='agent_message_chunk'&&u.content?.type==='text')emit({kind:'text',text:u.content.text});
  if(u.sessionUpdate==='agent_thought_chunk'&&u.content?.type==='text')emit({kind:'reasoning',text:u.content.text});
  if(['tool_call','tool_call_update'].includes(u.sessionUpdate))tool(u.toolCallId,u.title??u.kind??'native_tool',u.status==='completed'?'succeeded':u.status==='failed'?'failed':'running',JSON.stringify(u.content??[]),{input:u.rawInput});
 },async(method,p)=>{
  if(method==='session/request_permission'){
   const selected=await choosePermission({id:p.toolCall?.toolCallId,name:p.toolCall?.title??'native_tool',summary:p.toolCall?.title,preview:p.toolCall,options:(p.options??[]).map(o=>({id:o.optionId,label:o.name}))});
   return selected?{outcome:{outcome:'selected',optionId:selected}}:{outcome:{outcome:'cancelled'}};
  }
  if(method==='elicitation/create')return elicit(p.message,p.requestedSchema,p);
  throw Error('Unsupported ACP client request: '+method);
 });
 await rpc.call('initialize',{protocolVersion:1,clientCapabilities:{fs:{readTextFile:false,writeTextFile:false},terminal:false,elicitation:{form:{}},_meta:{'opencode/child-session-updates':true}},clientInfo:{name:'Natsum',version:'0.2.0'}});
 const opened=state.sessionId?await rpc.call('session/load',{sessionId:state.sessionId,cwd:runtime.workspace,mcpServers:Object.entries(mcpServers()).map(([name,s])=>({name,...s,headers:[]}))}):await rpc.call('session/new',{cwd:runtime.workspace,mcpServers:Object.entries(mcpServers()).map(([name,s])=>({name,...s,headers:[]}))});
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
 if(last.trim().startsWith('/compact'))emit({kind:'native',executor:'opencode',method:'session/prompt/result',params:result});
 if(compactionFailure)throw Error(compactionFailure);
 if(result.stopReason!=='end_turn')throw Error('Native turn stopped: '+result.stopReason);
 if(!actorMode)await settled();
 emit({kind:'done'});
 }catch(error){emit({kind:'error',message:'OpenCode ACP: '+error.message});if(!actorMode){process.exitCode=1;break;}}
 actorReady();
 }
}finally{clearInterval(backgroundTimer);rpc?.close();child?.kill('SIGTERM');}
