// The complete upstream ZCode Protocol runtime, not a reconstructed TurnMachine loop.
import {spawn} from 'node:child_process';import {appendFileSync as __zapp} from 'node:fs';
import {existsSync} from 'node:fs';
import {mkdir,writeFile,unlink} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {dirname,join,resolve} from 'node:path';
import {randomUUID} from 'node:crypto';
import {modelProtocol,requests,actorMode,actorControls,actorReady,emit,loadState,saveState,prompt,instructions,approve,tool,rpcProcess,question,choosePermission,mcpServers as nativeMcpServers,waitForNativeIdle,auxiliaryPhase,nativeStatus,bindOrigin} from '../native-runtime.mjs';
const cli=process.env.NATSUM_ZCODE_CLI??fileURLToPath(new URL('../../runtime/deps/zcode/zcode.cjs',import.meta.url));
let child,rpc,configFile,sessionId,finish,fail,answered=false,backgroundTimer,compactRequested=false,importedSession=false,ledgerSession=false;
let ownedRequestId;
let forwardHostRequests=false;
const hostRequests=new Map();
const queryBindings=new Map(),turnBindings=new Map();
const ledgerSessions=new Set();
const queryKey=value=>value?.replace(/^query_/,'');
const bindingKey=(sid,query)=>sid+'\0'+queryKey(query);
function adoptBinding({nativeSessionId,requestId,queryId,turnId,adopted=false}){
 if(typeof nativeSessionId!=='string'||typeof requestId!=='string')throw Error('Invalid native identity binding');
 const binding={requestId,adopted,answered:false};
 if(queryId)queryBindings.set(bindingKey(nativeSessionId,queryId),binding);
 if(turnId){turnBindings.set(turnId,binding);bindOrigin(turnId,requestId);}
 return binding;
}
async function captureNativeView(targetSessionId=sessionId,requestId=ownedRequestId,forceRows=false){
 const snapshot=await rpc.call('session/read',{sessionId:targetSessionId});
 let conversationRows,conversationRowsError;
 if(importedSession||ledgerSession||forceRows||ledgerSessions.has(targetSessionId)){
  try{
   let page,beforeRowId,rows=[],watermark;
   for(;;){
    page=await rpc.call('v4/conversation/rowsRange',{workspace:{workspacePath:snapshot.session.workspace.workspacePath,workspaceKey:snapshot.session.workspace.workspaceKey},sessionId:targetSessionId,clientMode:'desktop-continuous',limit:200,...(beforeRowId===undefined?{}:{beforeRowId})});
    const next=JSON.stringify([page.atLogEpoch,page.atRevision,page.atSeq]);
    if(watermark&&watermark!==next)throw Error('Original conversation rows changed during pagination');
    watermark=next;rows=[...page.rows,...rows];
    if(!page.hasMore)break;
    const first=page.rows[0]?.rowId;
    if(!Number.isFinite(first)||beforeRowId!==undefined&&first>=beforeRowId)throw Error('Original rows cursor did not advance');
    beforeRowId=first;
   }
   conversationRows={...page,rows,hasMore:false};
  }catch(error){conversationRowsError={message:error.message,...(error.code?{code:error.code}:{})};}
 }
 emit({kind:'native_snapshot',sessionId:targetSessionId,snapshot,requestId,...(conversationRows?{conversationRows}:{}),...(conversationRowsError?{conversationRowsError}:{})});
}
let nativeAuxiliaryPhase=false,phaseTask=Promise.resolve();
function setAuxiliaryPhase(active){
 if(!process.env.NATSUM_AUX_MODEL||nativeAuxiliaryPhase===active)return phaseTask;
 nativeAuxiliaryPhase=active;
 phaseTask=phaseTask.then(()=>auxiliaryPhase(active));
 phaseTask.catch(error=>fail?.(error));return phaseTask;
}
try{
 for await(const data of requests()){
 try{
 const {runtime}=data,state=await loadState(runtime);forwardHostRequests=runtime.nativeHostRequests===true||forwardHostRequests;
 // The service always sends a requestId; standalone protocol tests do not.
 // Synthesize a per-turn identity instead of failing the binding, matching the
 // tolerance of the other native runners (dsh/opencode/loop default or skip it).
 ownedRequestId=typeof data.requestId==='string'&&data.requestId?data.requestId:'zcode-turn-'+randomUUID();
 answered=false;ledgerSession=runtime.nativeWorktree===true;compactRequested=/^\/compact(?:\s|$)/.test(data.messages.at(-1).content.trim());
 const ended=new Promise((resolve,reject)=>{finish=resolve;fail=reject;});ended.catch(()=>{});
 if(!child){if(!existsSync(cli))throw Error('Native ZCode CLI is missing');
 const protocol=modelProtocol(runtime,{supported:['openai-chat-completions','openai-responses','anthropic-messages']});
 sessionId=runtime.nativeSessionId??state.sessionId??runtime.sessionId??'sess_'+randomUUID();const maximum=data.max_tokens??data.limits?.maxOutputTokens??65536;
 await mkdir(runtime.profile+'/config',{recursive:true,mode:0o700});configFile=runtime.profile+'/config/provider_config.json';
 const builtin=[process.env.NATSUM_ZCODE_BUILTIN_CONFIG,join(dirname(cli),'provider/zcode-builtin.json'),resolve(dirname(cli),'../config/provider/zcode-builtin.json')].filter(Boolean).find(existsSync);
 const config={schemaVersion:1,config:{providerConfigRules:{providerRules:[{providerId:'natsum',providerName:'Natsum',config:{group:'standard-personal',access:{type:'api-key',apiKey:process.env.NATSUM_OPENAI_API_KEY},api:{type:protocol.api,baseUrl:protocol.baseURL},personalModelIds:[data.model]}}]},modelConfigRules:{providerModelRules:[{providerId:'natsum',modelId:data.model,config:{enabled:true,properties:{contextWindow:data.limits?.contextWindow??262144,requiresMfjsToolSchema:false,inputFormat:{supportsText:true,supportsImage:false,supportsVideo:false,supportsAudio:false,supportsPdf:false},outputFormat:{supportsText:true},supportsToolCall:true,supportsJsonSchemaOutput:false,supportsNativeWebSearch:false,supportsMidConversationSystem:true},optionSpecs:{maxOutputTokens:{max:maximum,map:'{"max_tokens":maxOutputTokens}'},reasoningLevel:data.reasoning_effort?{values:['low','medium','high','xhigh','max'],map:'{"reasoning_effort":reasoningLevel}'}:{values:['none'],map:'{}'}}}}],manualProviderModelRules:[]},defaultModelSelection:{providerId:'natsum',modelId:data.model,options:{reasoningLevel:data.reasoning_effort??'none'}}}};
 if(runtime.modelConfig)config.config.modelConfigRules.providerModelRules[0].config=runtime.modelConfig;
 const selectedOptions=runtime.modelOptionValues??{reasoningLevel:data.reasoning_effort??'none'};
 config.config.defaultModelSelection.options=selectedOptions;
 await writeFile(configFile,JSON.stringify(config),{mode:0o600});
 // User configuration/plugins are shared only inside Natsum's owned HOME.
 // Per-actor MCP URLs belong to native create/resume, never global config.
 child=spawn(process.execPath,[cli,'app-server','--cwd',runtime.workspace,'--surface','desktop'],{cwd:runtime.workspace,env:{...process.env,HOME:process.env.NATSUM_ZCODE_HOME??runtime.profile,ZCODE_DATA_BASE_DIR:runtime.profile,ZCODE_PERSONAL_PROVIDER_CONFIG_FILE:configFile,...(builtin?{ZCODE_BUILTIN_PROVIDER_CONFIG_FILE:builtin}:{}),ZCODE_STORAGE_DIR:runtime.profile+'/storage',ZCODE_SESSION_DB_PATH:runtime.profile+'/sessions.db'},stdio:['pipe','pipe','pipe']});child.stderr.on('data',chunk=>{if(process.env.NATSUM_NATIVE_DEBUG==='1')process.stderr.write(chunk);try{__zapp('/tmp/zcode-sdk-stderr.log',chunk)}catch{}});
 const toolNames=new Map(),toolInputs=new Map();
 rpc=rpcProcess(child,(method,p)=>{
  const e=p.event??p,d=e.payload??e.data??{};
  const nativeSid=e.sessionId??p.sessionId,nativeTurn=e.turnId??p.turnId;
  let binding=turnBindings.get(nativeTurn)??queryBindings.get(bindingKey(nativeSid,d.queryId??d.inputId??d.intent?.sourceCommandId));
  if(e.type==='turn.started'&&binding&&nativeTurn){turnBindings.set(nativeTurn,binding);bindOrigin(nativeTurn,binding.requestId);}
  const requestId=binding?.requestId??(nativeSid?'unowned-native:'+nativeSid:ownedRequestId);
  emit({kind:'native',executor:'zcode',method,params:p,requestId});
  if(['compact_started','compact.started'].includes(e.type))void setAuxiliaryPhase(true);
  if(['compact_failed','compact.failed','compact_completed','compact.completed'].includes(e.type))void setAuxiliaryPhase(false);
  if(method==='state.updated'&&['session_compact_failed','session_compact_cancelled','session_compacted'].includes(p.reason))void setAuxiliaryPhase(false);
  if(compactRequested&&['compact_failed','compact.failed'].includes(e.type))fail(Error(d.reason?.message??d.message??'ZCode native compaction failed'));
  if(compactRequested&&['compact_completed','compact.completed'].includes(e.type))finish();
  if(compactRequested&&method==='state.updated'&&['session_compact_failed','session_compact_cancelled'].includes(p.reason))fail(Error('ZCode native compaction failed'));
  if(compactRequested&&method==='state.updated'&&p.reason==='session_compacted')finish();
  if(e.type==='part.delta'&&['text','reasoning'].includes(d.field)){emit({kind:d.field==='reasoning'?'reasoning':'text',text:d.delta,requestId});if(d.field==='text'){if(binding)binding.answered=true;if(requestId===ownedRequestId)answered=true;}}
  if(e.type==='tool.updated'){
   if(d.toolName)toolNames.set(d.toolCallId,d.toolName);
   if(d.input!==undefined)toolInputs.set(d.toolCallId,d.input);
   tool(d.toolCallId,toolNames.get(d.toolCallId)??'native_tool',d.kind==='error'?'failed':d.kind==='result'?'succeeded':'running',JSON.stringify(d.result??d),{input:d.input??toolInputs.get(d.toolCallId),requestId});
  }
  if(e.type==='turn.completed'){
   if(!(binding?.answered??answered)&&d.response)emit({kind:'text',text:d.response,requestId});if(d.usage)emit({kind:'usage',scope:'unreported',usage:d.usage,requestId});
   if(binding?.adopted){emit({kind:d.resultType==='success'||['cancelled','canceled','interrupted'].includes(d.resultType)?'done':'error',...(['cancelled','canceled','interrupted'].includes(d.resultType)?{cancelled:true}:{}),...(d.resultType==='success'?{}:{message:'ZCode turn '+d.resultType}),requestId});void captureNativeView(nativeSid,requestId).catch(error=>emit({kind:'native',executor:'zcode',method:'natsum/read-view-error',params:{message:error.message},requestId}));}
   else if(requestId===ownedRequestId){if(d.resultType==='success')finish();else fail(Error('ZCode turn '+d.resultType));}
  }
  if(e.type==='turn.failed'){const message=d.error?.message??d.message??'ZCode turn failed';if(binding?.adopted)emit({kind:'error',message,requestId});else if(requestId===ownedRequestId)fail(Error(message));}
 },async(method,p,packet)=>{
  if(method==='interaction/requestPermission'){
   const options=p.options??[];if(!options.length)throw Error('Native permission options are missing');
   // DSH-style: without the approvalPrompts preference the permission mode is the
   // policy, so an in-policy request is answered silently instead of popping a dialog.
   const selected=!runtime.approvalPrompts
     ?(options.find(o=>/allow|accept/i.test((o.optionId??'')+' '+(o.name??'')))??options[0]).optionId
     :await choosePermission({id:p.toolCallId??p.requestId,name:p.toolName??'native_tool',summary:p.reason??p.toolName,preview:p.input,options:options.map(o=>({id:o.optionId,label:o.name}))});
   return options.find(o=>o.optionId===selected)?.response??{decision:'deny'};
  }
  if(method==='interaction/requestUserInput'){
   const qs=p.questions??[{question:p.prompt??'请输入',header:'answer',options:[]}];
   const result=await question(qs.map((q,i)=>({id:String(i),question:q.question,options:q.options?.map(o=>({id:o.value,label:o.label,description:o.description})),multiple:q.multiSelect,allowFreeText:true})),p);
   return result.cancelled?{action:'cancel'}:{action:'accept',content:{answers:Object.fromEntries(qs.map((q,i)=>[q.question,result.answers[String(i)]]))}};
  }
  if(method==='session/requestRuntimePreferences'&&!forwardHostRequests)return {memoryEnabled:true,nativeSearchEnhancementsEnabled:true,toolSearchMode:'auto',totalTokensReminderEnabled:false,agentAlwaysBackgroundEnabled:true};
  if(method==='session/readReplyLanguage')return {replyLanguage:'zh-CN'};
  if(forwardHostRequests)return new Promise((resolve,reject)=>{
   const timer=setTimeout(()=>{hostRequests.delete(packet.id);reject(Object.assign(Error('Original Host request timed out'),{code:-32001}));},120000);
   hostRequests.set(packet.id,{resolve,reject,timer});
   emit({kind:'native_host_request',packet});
  });
  emit({kind:'native',executor:'zcode',method,params:p});throw Error('Unsupported native host request '+method);
 },{jsonrpc:false});
 child.once('exit',code=>fail(Error('ZCode exited '+code)));
 const nativeWorkspace=runtime.nativeWorkspacePath??runtime.workspace;
 const workspace={workspacePath:nativeWorkspace,workspaceKey:nativeWorkspace};
 const mcpServers=Object.entries(nativeMcpServers()).map(([name,s])=>({name,...s,headers:[],alwaysLoad:true}));
 actorControls({cancel:()=>rpc.call('session/stop',{sessionId}),shutdown:()=>child.kill('SIGTERM'),request:(method,params)=>{
  if(method==='natsum/host/enable-reverse'){forwardHostRequests=true;return true;}
  if(method==='natsum/host/cache-ledger'){ledgerSessions.add(params.sessionId);return captureNativeView(params.sessionId,undefined,true);}
  if(method==='natsum/host/respond'){
   const pending=hostRequests.get(params.id);if(!pending)throw Error('Original Host request is no longer pending');
   hostRequests.delete(params.id);clearTimeout(pending.timer);
   if(params.error)pending.reject(Object.assign(Error(params.error.message),{code:params.error.code,data:params.error.data}));else pending.resolve(params.result);
   return true;
  }
  if(method==='natsum/host/rpc'){
   const message={...(params.params??{})};
   const attach=holder=>{
    const configured=Object.entries(nativeMcpServers()).map(([name,s])=>({name,...s,headers:[],alwaysLoad:true}));
    const servers=holder.mcpServers??[];
    if(configured.some(server=>servers.some(other=>other.name===server.name)))throw Error('Reserved Natsum MCP server name');
    holder.mcpServers=[...servers,...configured];
   };
   if(['session/create','session/resume'].includes(params.method))attach(message);
   if(params.method==='v4/command'&&message.type==='createSession'){message.payload={...message.payload};attach(message.payload);}
   return rpc.call(params.method,message);
  }
  if(method==='natsum/host/bind-session'){
   sessionId=params.sessionId;importedSession=Boolean(params.importedHistory||importedSession);
   return saveState(runtime,{sessionId,...(importedSession?{nativeImported:true}:{})})
    .then(()=>captureNativeView()).then(()=>rpc.call('session/subscribe',{sessionId,deliveryKind:'desktop-continuous',includeSnapshot:false}));
  }
  if(method==='natsum/host/adopt'){
   adoptBinding(params);
   // 子智能体子会话在运行期内不进入 ready 态，session/subscribe 会被生命周期门
   // 挡住；其事件已经沿父会话流投递，订阅失败不阻断认领本身。
   return rpc.call('session/subscribe',{sessionId:params.nativeSessionId,deliveryKind:'desktop-continuous',includeSnapshot:false})
    .catch(error=>({adopted:true,subscribeError:String((error&&error.message)||error)}));
  }
  if(['session/create','session/resume','session/send','session/compact'].includes(method))throw Error('Use the owned native turn API for this operation');
  return rpc.call(method,params);
 }});
 if(runtime.operation!=='control'){
 if(state.sessionId||runtime.nativeSessionId)await rpc.call('session/resume',{sessionId,workspace,mcpServers,dynamicWorkflowEnabled:true,dynamicWorkflowMode:'alwaysOn'});
 else await rpc.call('session/create',{sessionId,workspace,mcpServers,model:{providerId:'natsum',modelId:data.model,options:runtime.modelOptionValues??{reasoningLevel:data.reasoning_effort??'none'}},mode:runtime.planMode||runtime.permission==='read-only'?'plan':runtime.permission==='danger-full-access'?'yolo':'guarded',persistence:runtime.persistence??'immediate',titleGenerationEnabled:false,dynamicWorkflowEnabled:true,dynamicWorkflowMode:'alwaysOn',thoughtLevel:data.reasoning_effort??'none',...(runtime.importedHistory?{importedHistory:runtime.importedHistory}:{})});
 await rpc.call('session/setMode',{sessionId,mode:runtime.planMode||runtime.permission==='read-only'?'plan':runtime.permission==='danger-full-access'?'yolo':'guarded'});
 importedSession=Boolean(runtime.importedHistory||state.nativeImported);
 await saveState(runtime,{sessionId,...(importedSession?{nativeImported:true}:{})});
 await captureNativeView();
 await rpc.call('session/subscribe',{sessionId,deliveryKind:'desktop-continuous',includeSnapshot:false});
 }

 if(actorMode)backgroundTimer=setInterval(()=>{void rpc.call('session/read',{sessionId}).then(snapshot=>{const p=snapshot.projection??snapshot.state?.projection??{};const count=(p.backgroundJobs??[]).filter(j=>j.status==='running').length;emit({kind:'background',scope:'actor',active:count>0,count});}).catch(()=>{});},500);
 for(const sig of ['SIGINT','SIGTERM'])process.once(sig,()=>{void rpc.call('session/stop',{sessionId}).finally(()=>child.stdin.end());});
 }
 const requestedSession=runtime.nativeSessionId??state.sessionId;
 if(requestedSession&&requestedSession!==sessionId){
  sessionId=requestedSession;
  const nativeWorkspace=runtime.nativeWorkspacePath??runtime.workspace;
  await rpc.call('session/resume',{sessionId,workspace:{workspacePath:nativeWorkspace,workspaceKey:nativeWorkspace},mcpServers:Object.entries(nativeMcpServers()).map(([name,s])=>({name,...s,headers:[],alwaysLoad:true})),dynamicWorkflowEnabled:true,dynamicWorkflowMode:'alwaysOn'});
  await saveState(runtime,{sessionId});
  await rpc.call('session/subscribe',{sessionId,deliveryKind:'desktop-continuous',includeSnapshot:false});
 }
 if(['initialize','control'].includes(runtime.operation)){emit({kind:'done'});actorReady();continue;}
 const compact=/^\/compact(?:\s+([\s\S]*))?$/.exec(data.messages.at(-1).content.trim());
 let auxiliaryWatch;
 const auxiliaryCompact=Boolean(compact&&process.env.NATSUM_AUX_MODEL);
 if(auxiliaryCompact)await setAuxiliaryPhase(true);
 try{
  if(auxiliaryCompact){let stopping=false;auxiliaryWatch=setInterval(async()=>{
   if(stopping)return;
   try{if((await nativeStatus()).auxiliaryFailed){stopping=true;await rpc.call('session/stop',{sessionId});fail(Error('9B auxiliary compaction failed; original context was retained'));}}
   catch(error){fail(error);}
  },100);}
  adoptBinding({nativeSessionId:sessionId,requestId:ownedRequestId,queryId:ownedRequestId});
  const operation=compact?rpc.call('session/compact',{sessionId,inputId:ownedRequestId,instructions:compact[1]}):
   rpc.call('session/send',{sessionId,inputId:ownedRequestId,queryId:ownedRequestId,modelSelection:{providerId:'natsum',modelId:data.model,options:runtime.modelOptionValues??{reasoningLevel:data.reasoning_effort??'none'}},content:[instructions(data),prompt(data,!state.sessionId)].filter(Boolean).join('\n\n')});
  // Native terminals release even an RPC whose acknowledgment is missing.
  operation.catch(()=>{});await Promise.race([operation,ended]);await ended;
 }finally{clearInterval(auxiliaryWatch);if(auxiliaryCompact)await setAuxiliaryPhase(false);}
 if(!actorMode)await waitForNativeIdle(async()=>{
  const snapshot=await rpc.call('session/read',{sessionId});
  const projection=snapshot.projection??snapshot.state?.projection??{};
  return !['running','waiting'].includes(projection.status)&&!(projection.backgroundJobs??[]).some(j=>j.status==='running');
 });
 await captureNativeView();
 emit({kind:'done'});
 }catch(error){emit({kind:'error',message:'ZCode native protocol: '+error.message});if(!actorMode){process.exitCode=1;break;}}
 actorReady();
 }
}finally{for(const pending of hostRequests.values()){clearTimeout(pending.timer);pending.reject(Error('Original Host connection closed'));}hostRequests.clear();clearInterval(backgroundTimer);rpc?.close();child?.kill('SIGTERM');if(configFile)await unlink(configFile).catch(()=>{});}
