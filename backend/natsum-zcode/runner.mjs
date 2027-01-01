// The complete upstream ZCode Protocol runtime, not a reconstructed TurnMachine loop.
import {spawnGuarded as spawn} from '../native-runtime.mjs';
import {existsSync} from 'node:fs';
import {mkdir,writeFile,unlink,rename} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {dirname,join,resolve} from 'node:path';
import {createHash,randomUUID} from 'node:crypto';
import {hostFileApproval,hostKnowledge,knowledgeReads,manualApproval} from '../native-runtime.mjs';
import {zcodeWindowsPreferences} from './windows-shell.mjs';
import {modelProtocol,requests,actorMode,actorControls,actorReady,admitActorTurn,emit,loadState,saveState,prompt,instructions,approve,workspacePath,tool,rpcProcess,question,choosePermission,mcpServers as nativeMcpServers,waitForNativeIdle,auxiliaryPhase,nativeStatus,bindOrigin} from '../native-runtime.mjs';
const cli=process.env.NATSUM_ZCODE_CLI??fileURLToPath(new URL('../../runtime/deps/zcode/zcode.cjs',import.meta.url));
let child,rpc,configFile,sessionId,finish,fail,answered=false,backgroundTimer,compactRequested=false,importedSession=false,ledgerSession=false;
let ownedRequestId;
let actorPermission;
let forwardHostRequests=false;
let draft;
const hostRequests=new Map();

// V4 attachments are owned by this CLI. Renderer staging refs are only valid
// in the host service and cannot be forwarded to the native session.
async function uploadImages(images,workspace){
 const refs=[],chunkSize=384*1024;
 for(const {data,mimeType} of images??[]){
  const bytes=Buffer.from(data,'base64'),totalChunks=Math.ceil(bytes.length/chunkSize);
  const fileName='image-'+(refs.length+1)+'.'+(mimeType==='image/jpeg'?'jpg':mimeType.split('/')[1]);
  const common={sessionId,connectionId:'natsum',uploadId:randomUUID()};
  try{
   const started=await rpc.call('v4/attachment/begin',{...common,workspace,fileName,mime:mimeType,
    totalBytes:bytes.length,totalChunks,checksum:'sha256:'+createHash('sha256').update(bytes).digest('hex')});
   let ref=started.ref;
   if(started.state!=='committed'){
    for(let chunkIndex=started.nextChunkIndex;chunkIndex<totalChunks;chunkIndex++){
     const chunk=bytes.subarray(chunkSize*chunkIndex,chunkSize*(chunkIndex+1));
     const ack=await rpc.call('v4/attachment/chunk',{...common,chunkIndex,dataBase64:chunk.toString('base64')});
     if(ack.nextChunkIndex!==chunkIndex+1)throw Error('Invalid ZCode image chunk acknowledgement');
    }
    ref=(await rpc.call('v4/attachment/commit',common)).ref;
   }
   refs.push({ref,fileName,mime:mimeType,bytes:bytes.length});
  }catch(error){await rpc.call('v4/attachment/abort',common).catch(()=>{});throw error;}
 }
 return refs;
}
const queryBindings=new Map(),turnBindings=new Map(),activeTurns=new Map();
const ledgerSessions=new Set();
const queryKey=value=>value?.replace(/^query_/,'');
const bindingKey=(sid,query)=>sid+'\0'+queryKey(query);
// The CLI admits V4 inputs against session_input before it runs the turn.
// A legacy empty "immediate" record has no session row yet. Mark it as an
// actual draft so the CLI's own admission persists the parent atomically.
function legacyCreate(message){
 if(!message.importedHistory && (message.persistence===undefined||message.persistence==='immediate'))message.persistence='deferred';
 return message;
}
// Only keep non-secret, non-executable draft settings. Never replay a prompt,
// restore another profile's session or copy a stale per-process MCP endpoint.
function emptyDraft(message,workspacePath){
 if(message.importedHistory||message.firstInput||message.permissionScope||message.cwd||
    message.parentSessionId||message.mcpServers?.length)return;
 const {titleGenerationEnabled,toolAllowlist,toolDenylist,additionalDirectories,
  dynamicWorkflowEnabled,dynamicWorkflowMode,offPeakToolEnabled}=message;
 return {workspacePath,titleGenerationEnabled,toolAllowlist,toolDenylist,additionalDirectories,
  dynamicWorkflowEnabled,dynamicWorkflowMode,offPeakToolEnabled};
}
// ZCode's Plan is an independent mode that excludes active goals. Preserve
// ordinary read-only permissions with the native session tool surface.
const readOnlyTools=['Read','Glob','Grep','WebSearch','WebFetch','TodoRead','TodoWrite','AskUserQuestion',
 'mcp__natsum_web__web_search','mcp__natsum_web__web_fetch',...knowledgeReads.map(t=>'mcp__natsum_host__'+t)];
function allowedTools(runtime){
 return runtime.planMode?[...readOnlyTools,'ExitPlanMode']:readOnlyTools;
}
const restrictToFiles=process.env.NATSUM_FILE_TOOLS_ONLY==='1';
const confinedWindows=process.platform==='win32'&&!!process.env.NATSUM_WINDOWS_SANDBOX_PREFIX&&
 process.env.NATSUM_WORKSPACE_SANDBOX==='1';
const shellTools=['Bash','PowerShell','Shell','Terminal','RunCommand'];
function restrictInput(input){
 if(restrictToFiles&&input)input.toolDisallowlist=[...new Set([...(input.toolDisallowlist??[]),...shellTools])];
}
function permissionMode(runtime,requested){
 if(runtime.planMode||runtime.permission==='read-only')return 'build';
 if(runtime.permission==='danger-full-access')return ['build','edit','guarded'].includes(requested)?requested:'yolo';
 // Guarded 可在宿主询问前直接写入。无文件沙箱时由 build 逐次检查路径。
 if(process.env.NATSUM_WORKSPACE_SANDBOX!=='1')return 'build';
 return ['build','edit'].includes(requested)?requested:'guarded';
}
function restrictV4(message,runtime){
 const {type,payload}=message;
 // 这两个原生应答会持久切换模式，并非普通的单次审批。
 if(type==='resolveInteraction'){
  const id=payload?.answer?.optionId,mode=permissionMode(runtime);
  if(id==='fullAccess'&&mode!=='yolo'||id==='allowAndSwitchGuarded'&&mode==='build')
   throw Error('请先在会话权限菜单中授权此模式');
 }
 if(!['sendText','sendGoalCommand','editUserQuery','editQueueItem','applyQueueItemsConfig'].includes(type))return;
 if(type==='sendText')restrictInput(payload);
 if(payload?.mode==='yolo'&&runtime.permission!=='danger-full-access'||
    runtime.planMode&&payload?.planEnabled===false)throw Error('输入模式与当前会话权限不符');
 if(['guarded','edit'].includes(payload?.mode)){
  message.payload={...payload,mode:permissionMode(runtime,payload.mode)};
 }
}
async function restoreMode(id,runtime){
 // ZCode 把 plan 单独存为 planEnabled。直接 setMode(plan) 会继承
 // 上次会话的 yolo，退出时也会恢复它。先收紧原生基础权限再开启计划。
 await rpc.call('session/setMode',{sessionId:id,mode:permissionMode(runtime)});
 if(runtime.planMode)await rpc.call('session/setMode',{sessionId:id,mode:'plan'});
}
function restrictTools(message,runtime){
 if(runtime.permission==='read-only'&&!manualApproval(runtime)){
  const allowed=allowedTools(runtime);
  message.toolAllowlist=message.toolAllowlist?.filter(name=>allowed.includes(name))??allowed;
  if(message.mcpServers)message.mcpServers=message.mcpServers.filter(server=>server.name==='natsum_web'||server.name==='natsum_host');
 }
 return message;
}
// V4 createSession's strict payload has no toolAllowlist. On read-only
// sessions create its original deferred record via session/create (the same
// operation used by the CLI V4 bridge), then admit firstInput via V4 sendText.
// The only composed reply is the envelope around those native results.
async function createRestrictedSession(message,runtime,workspace,attach,model){
 const p=message.payload,config=p.config??{},first=p.firstInput;
 if(p.permissionScope||p.cwd||p.worktreeCreation)throw Error('Restricted creation requires an ordinary workspace');
 const create={workspace,sessionId:p.sessionId,persistence:'deferred',mode:'build',
  model:first?.modelSelection??config.modelSelection??model,titleGenerationEnabled:false};
 for(const name of ['additionalDirectories','offPeakToolEnabled','dynamicWorkflowEnabled','dynamicWorkflowMode']){
  if(p[name]!==undefined)create[name]=p[name];
 }
 const marker=emptyDraft(create,workspace.workspacePath);
 attach(create);
 const snapshot=await rpc.call('session/create',restrictTools(create,runtime));
 const sid=snapshot.session.sessionId;
 if(runtime.planMode)await rpc.call('session/setMode',{sessionId:sid,mode:'plan'});
 if(config.followupMode){
  const ack=await rpc.call('v4/command',{...message,commandId:randomUUID(),sessionId:sid,type:'setFollowupMode',
   baseRevision:0,payload:{mode:config.followupMode}});
  if(!['accepted','duplicate','noop'].includes(ack.status))return ack;
 }
 const created={type:'createSession',sessionId:sid};
 if(!first){
  draft=marker;
  return {commandId:message.commandId,status:'accepted',revisionAtDecision:snapshot.runtime.stateRevision,result:created};
 }
 const ack=await rpc.call('v4/command',{...message,sessionId:sid,type:'sendText',payload:{...first,mode:'build',planEnabled:!!runtime.planMode}});
 if(!['accepted','duplicate'].includes(ack.status))return ack;
 if(ack.result?.type!=='inputAccepted')throw Error('ZCode did not confirm the initial input');
 const {type,...input}=ack.result;
 draft=undefined;
 return {...ack,result:{...created,input}};
}
function adoptBinding({nativeSessionId,requestId,queryId,turnId,adopted=false}){
 if(typeof nativeSessionId!=='string'||typeof requestId!=='string')throw Error('Invalid native identity binding');
 const binding={requestId,adopted,answered:false};
 if(queryId)queryBindings.set(bindingKey(nativeSessionId,queryId),binding);
 if(turnId){turnBindings.set(turnId,binding);activeTurns.set(nativeSessionId,turnId);bindOrigin(turnId,requestId);}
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
 const runtime={...data.runtime};
 if(runtime.planMode||!['workspace-write','danger-full-access'].includes(runtime.permission))runtime.permission='read-only';
 // An allowlist also pre-approves the listed tools. Deny command tools at
 // input instead, so build mode still asks for each manual Write/Edit.
 restrictInput(runtime);
 const requestedPermission=JSON.stringify([runtime.permission,!!runtime.planMode,manualApproval(runtime)]);
 if(child&&actorPermission!==requestedPermission)throw Error('ZCode 权限已变更，请重新连接本会话');
 const state=await loadState(runtime);forwardHostRequests=runtime.nativeHostRequests===true||forwardHostRequests;
 // The service always sends a requestId; standalone protocol tests do not.
 // Synthesize a per-turn identity instead of failing the binding, matching the
 // tolerance of the other native runners (dsh/opencode/loop default or skip it).
 ownedRequestId=typeof data.requestId==='string'&&data.requestId?data.requestId:'zcode-turn-'+randomUUID();
 answered=false;ledgerSession=runtime.nativeWorktree===true;compactRequested=/^\/compact(?:\s|$)/.test(data.messages.at(-1).content.trim());
 const ended=new Promise((resolve,reject)=>{finish=resolve;fail=reject;});ended.catch(()=>{});
 if(!child){if(!existsSync(cli))throw Error('Native ZCode CLI is missing');
 actorPermission=requestedPermission;
 const protocol=modelProtocol(runtime,{supported:['openai-chat-completions','openai-responses','anthropic-messages']});
 sessionId=runtime.nativeSessionId??state.sessionId??runtime.sessionId??'sess_'+randomUUID();const maximum=data.max_tokens??data.limits?.maxOutputTokens??65536;
 await mkdir(runtime.profile+'/config',{recursive:true,mode:0o700});configFile=runtime.profile+'/config/provider_config.json';
 const builtin=[process.env.NATSUM_ZCODE_BUILTIN_CONFIG,join(dirname(cli),'provider/zcode-builtin.json'),resolve(dirname(cli),'../config/provider/zcode-builtin.json')].filter(Boolean).find(existsSync);
 const config={schemaVersion:1,config:{providerConfigRules:{providerRules:[{providerId:'natsum',providerName:'Natsum',config:{group:'standard-personal',access:{type:'api-key',apiKey:process.env.NATSUM_OPENAI_API_KEY},api:{type:protocol.api,baseUrl:protocol.baseURL},personalModelIds:[data.model]}}]},modelConfigRules:{providerModelRules:[{providerId:'natsum',modelId:data.model,config:{enabled:true,properties:{contextWindow:data.limits?.contextWindow??262144,requiresMfjsToolSchema:false,inputFormat:{supportsText:true,supportsImage:data.limits?.supportsImage===true,supportsVideo:false,supportsAudio:false,supportsPdf:false},outputFormat:{supportsText:true},supportsToolCall:true,supportsJsonSchemaOutput:false,supportsNativeWebSearch:false,supportsMidConversationSystem:true},optionSpecs:{maxOutputTokens:{max:maximum,map:'{"max_tokens":maxOutputTokens}'},reasoningLevel:data.reasoning_effort?{values:['low','medium','high','xhigh','max'],map:'{"reasoning_effort":reasoningLevel}'}:{values:['none'],map:'{}'}}}}],manualProviderModelRules:[]},defaultModelSelection:{providerId:'natsum',modelId:data.model,options:{reasoningLevel:data.reasoning_effort??'none'}}}};
 if(runtime.modelConfig)config.config.modelConfigRules.providerModelRules[0].config=runtime.modelConfig;
 const selectedOptions=runtime.modelOptionValues??{reasoningLevel:data.reasoning_effort??'none'};
 config.config.defaultModelSelection.options=selectedOptions;
 await writeFile(configFile,JSON.stringify(config),{mode:0o600});
 // Keep switchModelConfig on the original CLI, including its revision and
 // duplicate checks. Register only the selected, host-validated model. The
 // relay is still bound to the old turn until its next authenticated dispatch.
 let registration=Promise.resolve();
 async function registerModel({modelId,modelConfig,limits,effort}){
  if(!modelId||typeof modelId!=='string')throw Error('Missing model');
  const models=config.config.providerConfigRules.providerRules[0].config.personalModelIds;
  const rules=config.config.modelConfigRules.providerModelRules;
  if(!models.includes(modelId)){
   const spec=modelConfig??structuredClone(rules[0].config);
   if(!modelConfig){
    spec.properties.contextWindow=limits.contextWindow;
    spec.properties.inputFormat.supportsImage=limits.supportsImage===true;
    spec.optionSpecs.maxOutputTokens.max=limits.maxOutputTokens;
    spec.optionSpecs.reasoningLevel=effort?{values:['low','medium','high','xhigh','max'],map:'{"reasoning_effort":reasoningLevel}'}:{values:['none'],map:'{}'};
   }
   const temporary=configFile+'.'+randomUUID()+'.tmp';
   models.push(modelId);rules.push({providerId:'natsum',modelId,config:spec});
   try{
    await writeFile(temporary,JSON.stringify(config),{mode:0o600,flag:'wx'});
    await rename(temporary,configFile);
   }catch(error){models.pop();rules.pop();throw error;}
   finally{await unlink(temporary).catch(()=>{});}
  }
  return rpc.call('provider/refreshRegistry',{reason:'natsum-model-selection'});
 }
 // User configuration/plugins are shared only inside Natsum's owned HOME.
 // Per-actor MCP URLs belong to native create/resume, never global config.
 const pluginPath=fileURLToPath(new URL('./plugin-path.cjs',import.meta.url));
 const preload=process.env.NATSUM_ZCODE_HOME?['--require',pluginPath]:[];
 // ZCode expands ~/.zcode/cli through os.homedir(), which reads USERPROFILE
 // on Windows. Align it with the management process, keeping the ledger,
 // provider config and other storage private to this session.
 const home=process.env.NATSUM_ZCODE_HOME??runtime.profile;
 child=spawn(process.execPath,[...preload,cli,'app-server','--cwd',runtime.workspace,'--surface','desktop'],{cwd:runtime.workspace,env:{...process.env,
  ...(confinedWindows?{NATSUM_SANDBOX_SHELL_OWNER:'zcode'}:{}),
  HOME:home,...(process.platform==='win32'?{USERPROFILE:home}:{}),
  ZCODE_DATA_BASE_DIR:runtime.profile,ZCODE_PERSONAL_PROVIDER_CONFIG_FILE:configFile,...(builtin?{ZCODE_BUILTIN_PROVIDER_CONFIG_FILE:builtin}:{}),
  ZCODE_STORAGE_DIR:join(runtime.profile,'storage'),ZCODE_SESSION_DB_PATH:join(runtime.profile,'sessions.db')},
  stdio:['pipe','pipe',process.env.NATSUM_NATIVE_DEBUG==='1'?'inherit':'ignore']});
 const toolCalls=new Map();
 const childMirrors=new Map();
 const launches=new Map();
 async function finishChild(launch,d){
  // The launch receipt is private model context. Read the UI summary from
  // the official session directory, never its outputFile or notification XML.
  const {parent,requestId,call}=launch;
  const {agentId,childSessionId,executionId,parentToolCallId:id}=d;
  const state=d.status==='completed'?'succeeded':d.status==='failed'?'failed':'cancelled';
  let entry;
  try{
   const {ended}=await rpc.call('session/subagents',{sessionId:parent,endedLimit:100});
   entry=ended.items.find(row=>row.childSessionId===childSessionId&&row.agentId===agentId&&row.toolCallId===id);
  }catch{} // The terminal still stands if the parent was already closed.
  tool(id,call.name,state,entry?.summary??'',{requestId,agentId,childSessionId,executionId,
   input:call.input,started:call.started,...(entry?.endedAt!==undefined?{ended:entry.endedAt}:{})});
 }
 const appCalls=new Set();
 const pendingSteers=new Map();
 // 等待用户时，ZCode 会用新的 server-* 编号反复送达同一 requestId。
 // 保留每次 RPC 的回包，只让同一会话、轮次和完全相同的原生请求创建一张卡。
 const interactionReplies=new Map();
 function respondOnce(method,params,prompt){
  if(!params.requestId||!params.sessionId)return prompt();
  const owner=turnBindings.get(params.turnId)?.requestId??ownedRequestId;
  const key=createHash('sha256').update(JSON.stringify([owner,method,params])).digest('hex');
  const previous=interactionReplies.get(key);
  if(previous)return previous;
  const reply=Promise.resolve().then(prompt);
  interactionReplies.set(key,reply);
  // 回包与已在途的重发帧可能交错。仅在应答结束后短暂保留，等待本身不续期。
  const expire=()=>setTimeout(()=>interactionReplies.delete(key),30000).unref();
  reply.then(expire,expire);
  return reply;
 }
 rpc=rpcProcess(child,(method,p)=>{
  const e=p.event??p,d=e.payload??e.data??{};
  const nativeSid=e.sessionId??p.sessionId,nativeTurn=e.turnId??p.turnId;
  let binding=turnBindings.get(nativeTurn)??queryBindings.get(bindingKey(nativeSid,d.queryId??d.inputId??d.intent?.sourceCommandId));
  if(e.type==='turn.started'&&binding&&nativeTurn){
   turnBindings.set(nativeTurn,binding);activeTurns.set(nativeSid,nativeTurn);bindOrigin(nativeTurn,binding.requestId);
  }
  if((e.type==='turn.completed'||e.type==='turn.failed')&&activeTurns.get(nativeSid)===nativeTurn)activeTurns.delete(nativeSid);
  if(e.type==='turn.steerQueued'){
   const pending=pendingSteers.get(d.inputId);
   if(pending&&pending.turnId===d.targetTurnId&&pending.sid===nativeSid)pending.delivery=d.delivery;
  }
  const requestId=binding?.requestId??(nativeSid?'unowned-native:'+nativeSid:ownedRequestId);
  emit({kind:'native',executor:'zcode',method,params:p,requestId});
  if(e.type==='session.updated'&&d.childSessionId&&d.agentId&&d.parentToolCallId){
   const parentCall=toolCalls.get([nativeSid,nativeTurn,d.parentToolCallId].join('\0'));
   if(parentCall&&d.status==='running'){
    Object.assign(parentCall,{agentId:d.agentId,childSessionId:d.childSessionId});
    if(d.background&&d.executionId){
     parentCall.executionId=d.executionId;
     launches.set(d.executionId,{parent:nativeSid,requestId,id:d.parentToolCallId,call:parentCall});
    }
   }
   if(!d.parked&&['completed','failed','cancelled','stopped','aborted'].includes(d.status)){
    const launch=launches.get(d.executionId);
    if(launch&&launch.parent===nativeSid&&launch.id===d.parentToolCallId&&
       launch.call.childSessionId===d.childSessionId&&launch.call.agentId===d.agentId){
     launches.delete(d.executionId);
     void finishChild(launch,d);
    }
    const child=childMirrors.get(d.childSessionId);
    if(child&&child.parentSessionId===nativeSid&&child.executionId===d.executionId&&child.agentId===d.agentId)
     childMirrors.delete(d.childSessionId);
   }
  }
  if(['compact_started','compact.started'].includes(e.type))void setAuxiliaryPhase(true);
  if(['compact_failed','compact.failed','compact_completed','compact.completed'].includes(e.type))void setAuxiliaryPhase(false);
  if(method==='state.updated'&&['session_compact_failed','session_compact_cancelled','session_compacted'].includes(p.reason))void setAuxiliaryPhase(false);
  if(compactRequested&&['compact_failed','compact.failed'].includes(e.type))fail(Error(d.reason?.message??d.message??'ZCode native compaction failed'));
  if(compactRequested&&['compact_completed','compact.completed'].includes(e.type))finish();
  if(compactRequested&&method==='state.updated'&&['session_compact_failed','session_compact_cancelled'].includes(p.reason))fail(Error('ZCode native compaction failed'));
  if(compactRequested&&method==='state.updated'&&p.reason==='session_compacted')finish();
  const field=e.type==='part.delta'?d.field:e.type==='model.streaming'?
   ({text_delta:'text',reasoning_delta:'reasoning'})[d.kind]:undefined;
  if(['text','reasoning'].includes(field)&&typeof d.delta==='string'&&d.delta){
   // Some protocol revisions carry both raw model and message-part deltas.
   // One stream per field avoids rendering every token twice.
   if(binding)(binding.streams??={})[field]??=e.type;
   if(!binding||binding.streams[field]===e.type){
    emit({kind:field,text:d.delta,requestId});
    if(field==='text'){if(binding)binding.answered=true;if(requestId===ownedRequestId)answered=true;}
   }
  }
  // Permission denials finish before the executor starts. In that case ZCode
  // sends permission.resolved + a batch summary, without a tool result.
  const rejected=e.type==='permission.resolved'&&d.decision==='deny';
  const recoveredError=e.type==='streamRecovery.updated'&&d.kind==='tool_error';
  if((rejected||recoveredError)&&d.toolCallId){
   const key=[nativeSid,nativeTurn,d.toolCallId].join('\0'),call=toolCalls.get(key);
   if(call?.started!==undefined){
    tool(d.toolCallId,call.name??d.toolName??'native_tool',rejected?'cancelled':'failed',d.reason??d.message??'',
     {input:call.input,requestId:call.owner??requestId,started:call.started});
    toolCalls.delete(key);
   }
  }
  // batch is a summary of already delivered results, not an extra tool.
  // The CLI strips duplicate scheduled.input when model.streaming carried it.
  if(typeof d.toolCallId==='string'&&d.toolCallId&&
      (e.type==='model.streaming'&&d.kind==='tool_call'||e.type==='tool.updated'&&d.kind!=='batch')){
   // ZCode deliberately mirrors a child tool into its parent's event log.
   // Keep that native event unchanged. Project the tool card only to the
   // matching gated child; a subscribed child already has its own stream.
   const key=[nativeSid,nativeTurn,d.toolCallId].join('\0');
   const call=toolCalls.get(key)??{};
   if(d.childSessionId&&d.childSessionId!==nativeSid&&d.parentToolCallId&&d.agentId){
    const child=childMirrors.get(d.childSessionId);
    if(!child||child.parentSessionId!==nativeSid||child.agentId!==d.agentId||
       child.parentToolCallId!==d.parentToolCallId||d.executionId&&d.executionId!==child.executionId)return;
    call.owner=child.requestId;
   }
   if(d.toolName)call.name=d.toolName;
   if(d.input!==undefined)call.input=d.input;
   toolCalls.set(key,call);
   if(e.type==='tool.updated'){
    const done=d.kind==='result'||d.kind==='error';
    const execution=d.result?.perf?.detail?.command;
    const failed=shellTools.includes(call.name)&&(execution?.status==='failed'||execution?.timedOut||
      Number.isInteger(execution?.exitCode)&&execution.exitCode!==0);
    // ZCode reports a completed MCP transport as success even when the
    // host returned isError. Its host adapter wraps that case in a fixed
    // prefix. Never classify prose inside a document or a shell result.
    const mcp=d.result?.display;
    const hostError=mcp?.kind==='mcp_tool'&&mcp.serverName==='natsum_host'&&(
      mcp.ui?.isError===true||d.result?.isError===true||
      typeof d.result?.content==='string'&&d.result.content.startsWith('MCP tool returned an error:\n'));
    const state=!done?'running':d.kind==='error'||d.result?.success===false||failed||hostError?'failed':'succeeded';
    call.started??=typeof d.startedAt==='number'?d.startedAt:Date.now();
    const extra={input:call.input,requestId:call.owner??requestId,started:call.started};
    if(call.childSessionId)Object.assign(extra,{agentId:call.agentId,childSessionId:call.childSessionId,executionId:call.executionId});
    for(const name of ['parentToolCallId','agentId','childSessionId','description','elapsedMs','pid','outputPreview','stdoutTail','stderrTail']){
     if(d[name]!==undefined)extra[name]=d[name];
    }
    if(call.executionId&&done){
     if(state==='succeeded'){
      if(launches.has(call.executionId))tool(d.toolCallId,call.name,'running','',extra);
     }else if(launches.delete(call.executionId))tool(d.toolCallId,call.name,state,'',extra);
    }else{
     tool(d.toolCallId,call.name??'native_tool',state,done?JSON.stringify(d.result??d.error??d):'',extra);
    }
    if(done)toolCalls.delete(key);
   }
  }
  if(e.type==='turn.completed'){
   if(!(binding?.answered??answered)&&d.response)emit({kind:'text',text:d.response,requestId});if(d.usage)emit({kind:'usage',scope:'unreported',usage:d.usage,requestId});
   if(binding?.adopted){emit({kind:d.resultType==='success'||['cancelled','canceled','interrupted'].includes(d.resultType)?'done':'error',...(['cancelled','canceled','interrupted'].includes(d.resultType)?{cancelled:true}:{}),...(d.resultType==='success'?{}:{message:'ZCode turn '+d.resultType}),requestId});void captureNativeView(nativeSid,requestId).catch(error=>emit({kind:'native',executor:'zcode',method:'natsum/read-view-error',params:{message:error.message},requestId}));}
   else if(requestId===ownedRequestId){if(d.resultType==='success')finish();else fail(Error('ZCode turn '+d.resultType));}
  }
  if(e.type==='turn.failed'){const message=d.error?.message??d.message??'ZCode turn failed';if(binding?.adopted)emit({kind:'error',message,requestId});else if(requestId===ownedRequestId)fail(Error(message));}
 },async(method,p,packet)=>{
  if(method==='interaction/requestPermission'&&!p.turnId&&p.toolName?.startsWith('mcp__')&&appCalls.size){
   // This is a user action in an MCP App. It has no owning model turn.
   return new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{hostRequests.delete(packet.id);resolve({decision:'deny'});},120000);
    hostRequests.set(packet.id,{resolve,reject,timer});
    emit({kind:'native_mcp_ui_permission',packet});
   });
  }
  if(method==='interaction/requestPermission')return respondOnce(method,p,async()=>{
   const manual=manualApproval(runtime);
   const edit=['Write','Edit','MultiEdit','NotebookEdit'].includes(p.toolName);
   if(restrictToFiles&&shellTools.includes(p.toolName))return {decision:'deny'};
   if(runtime.permission==='read-only'&&!manual&&!allowedTools(runtime).includes(p.toolName))return {decision:'deny'};
   if((runtime.permission==='workspace-write'||manual)&&edit){
    const target=p.input?.file_path??p.input?.path??p.input?.notebook_path;
    if(!await workspacePath(runtime.workspace,target))return {decision:'deny',reason:'Outside the workspace. Request one exact file change with natsum_host request_file_change.'};
   }
   const offered=p.options??[];if(!offered.length)throw Error('Native permission options are missing');
   const options=runtime.permission==='danger-full-access'?offered:offered.filter(o=>
     o.kind==='deny'||o.kind==='allow_once'&&o.response?.decision==='allow'&&!o.response.permissionUpdates?.length&&!o.response.modifiedInput);
   // Guarded 自行放行普通调用。内核仍发出的单次确认必须由用户回答。
   // 旧版 RPC 不转发 approvalMode，保留了只有 allow_once/deny 的选项集。
   const explicit=permissionMode(runtime)==='guarded'||p.approvalMode==='user-once'||
    offered.every(o=>o.kind==='allow_once'||o.kind==='deny');
   const automatic=hostFileApproval(p.toolName)||hostKnowledge(p.toolName,true)||!explicit&&(readOnlyTools.includes(p.toolName)||
      runtime.permission==='workspace-write'&&edit||runtime.permission==='danger-full-access');
   const selected=automatic
     ?options.find(o=>o.kind==='allow_once'&&o.response?.decision==='allow'&&
        !o.response.permissionUpdates?.length&&!o.response.modifiedInput)?.optionId
     :await choosePermission({id:p.toolCallId??p.requestId,name:p.toolName??'native_tool',summary:p.reason??p.toolName,preview:p.input,options:options.map(o=>({id:o.optionId,label:o.name}))});
   return options.find(o=>o.optionId===selected)?.response??{decision:'deny'};
  });
  if(method==='interaction/requestUserInput')return respondOnce(method,p,async()=>{
   const qs=p.questions??[{question:p.prompt??'请输入',header:'answer',options:[]}];
   const review=p.schema?.interaction==='plan_approval'&&p.toolName==='ExitPlanMode';
   const result=await question(qs.map((q,i)=>({
    id:String(i),question:q.question,header:q.header,options:q.options?.map(o=>({id:o.value,label:o.label,description:o.description,preview:o.preview})),multiple:q.multiSelect,allowFreeText:true,
    ...(review&&i===0?{header:'计划',question:'批准并退出计划模式？',detail:p.input?.plan,
     intent:{kind:'plan-review',approve:'approve',callId:p.toolCallId},multiple:false,
     options:[{id:'approve',label:'批准'},{id:'revise',label:'继续计划'}]}:{}),
   })),p,{requestId:turnBindings.get(p.turnId)?.requestId});
   if(review&&!result.cancelled&&result.answers?.['0']==='revise')return {action:'accept',content:{answer:'用户要求继续完善计划'}};
   return result.cancelled?{action:'cancel'}:{action:'accept',content:{answers:Object.fromEntries(qs.map((q,i)=>[q.question,result.answers[String(i)]]))}};
  });
  if(method==='session/requestRuntimePreferences'&&!forwardHostRequests){
   const defaults={memoryEnabled:true,nativeSearchEnhancementsEnabled:true,toolSearchMode:'auto',totalTokensReminderEnabled:false,agentAlwaysBackgroundEnabled:true};
   return confinedWindows?zcodeWindowsPreferences(defaults):defaults;
  }
  if(method==='session/readReplyLanguage')return {replyLanguage:'zh-CN'};
  if(forwardHostRequests){
   const answer=await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{hostRequests.delete(packet.id);reject(Object.assign(Error('Original Host request timed out'),{code:-32001}));},120000);
    hostRequests.set(packet.id,{resolve,reject,timer});
    emit({kind:'native_host_request',packet});
   });
   return confinedWindows&&method==='session/requestRuntimePreferences'&&answer?zcodeWindowsPreferences(answer):answer;
  }
  emit({kind:'native',executor:'zcode',method,params:p});throw Error('Unsupported native host request '+method);
 },{jsonrpc:false});
 child.once('exit',code=>fail(Error('ZCode exited '+code)));
 const nativeWorkspace=runtime.nativeWorkspacePath??runtime.workspace;
 const workspace={workspacePath:nativeWorkspace,workspaceKey:nativeWorkspace};
 const mcpServers=Object.entries(nativeMcpServers()).map(([name,s])=>({name,...s,headers:[],alwaysLoad:true}));
 actorControls({cancel:()=>rpc.call('session/stop',{sessionId}),shutdown:()=>child.kill('SIGTERM'),request:(method,params)=>{
  if(method==='natsum/steer'){
   const turnId=activeTurns.get(sessionId);
   if(!turnId||turnBindings.get(turnId)?.requestId!==params.requestId||!params.inputId||!params.text?.trim()){
    return {accepted:false,reasonCode:'stale_turn'};
   }
   // The V4 owner may itself route a late guide to its queue or a new turn.
   // All three accepted deliveries are authoritative and must never be replayed.
   const pending={turnId,sid:sessionId};
   pendingSteers.set(params.inputId,pending);
   return rpc.call('v4/command',{workspace,sessionId,commandId:params.inputId,clientId:'natsum',
    type:'sendText',issuedAt:Date.now(),payload:{text:params.text,requestedDelivery:'guide'}}).then(ack=>{
     if(['accepted','duplicate'].includes(ack.status))return {accepted:true,turnId,delivery:pending.delivery??ack.result?.delivery??'guide'};
     if(['stale','rejected','noop'].includes(ack.status))return {accepted:false,reasonCode:ack.reasonCode??ack.status};
     throw Error(ack.message??'ZCode guide delivery unconfirmed');
    }).finally(()=>pendingSteers.delete(params.inputId));
  }
  if(method==='natsum/host/turn-binding'){
   if(!params.turnId||activeTurns.get(params.sessionId)!==params.turnId)return null;
   return turnBindings.get(params.turnId)?.requestId??null;
  }
  if(method==='natsum/host/enable-reverse'){forwardHostRequests=true;return true;}
  if(method==='natsum/host/register-model'){
   const result=registration.then(()=>registerModel(params));
   registration=result.catch(()=>{});
   return result;
  }
  if(method==='natsum/host/cache-ledger'){ledgerSessions.add(params.sessionId);return captureNativeView(params.sessionId,undefined,true);}
  if(method==='natsum/host/respond'){
   const pending=hostRequests.get(params.id);if(!pending)throw Error('Original Host request is no longer pending');
   hostRequests.delete(params.id);clearTimeout(pending.timer);
   if(params.error)pending.reject(Object.assign(Error(params.error.message),{code:params.error.code,data:params.error.data}));else pending.resolve(params.result);
   return true;
  }
  if(method==='mcp/uiCallTool'){
   appCalls.add(params.callId);
   return rpc.call(method,params).finally(()=>appCalls.delete(params.callId));
  }
  if(method==='natsum/host/rpc'){
   const message={...(params.params??{})};
   if(params.method==='v4/command')restrictV4(message,runtime);
   const attach=holder=>{
    const configured=Object.entries(nativeMcpServers()).map(([name,s])=>({name,...s,headers:[],alwaysLoad:true}));
    const servers=holder.mcpServers??[];
    if(configured.some(server=>servers.some(other=>other.name===server.name)))throw Error('Reserved Natsum MCP server name');
    holder.mcpServers=[...servers,...configured];
   };
   let creating=false,marker;
   if(params.method==='session/create'){
    creating=true;
    message.mode=permissionMode(runtime,message.mode);
    marker=emptyDraft(legacyCreate(message),nativeWorkspace);
   }
   if(['session/create','session/resume'].includes(params.method)){attach(message);restrictTools(message,runtime);}
   if(params.method==='v4/command'&&message.type==='createSession'){
    message.payload={...message.payload};
    if(runtime.permission==='read-only'&&!manualApproval(runtime))return createRestrictedSession(message,runtime,workspace,attach,
     {providerId:'natsum',modelId:data.model,options:selectedOptions});
    creating=true;
    restrictInput(message.payload.firstInput);
    const mode=permissionMode(runtime,message.payload.firstInput?.mode??message.payload.config?.mode);
    message.payload.config={...message.payload.config,mode};
    if(message.payload.firstInput)message.payload.firstInput={...message.payload.firstInput,mode};
    marker=emptyDraft(message.payload,nativeWorkspace);
    attach(message.payload);
   }
   return rpc.call(params.method,message).then(async result=>{
    if(params.method==='session/resume'||params.method==='session/create'&&runtime.planMode){
     const target=result.session.sessionId;
     if(params.method==='session/resume')await restoreMode(target,runtime);
     else await rpc.call('session/setMode',{sessionId:target,mode:'plan'});
     result=await rpc.call('session/read',{sessionId:target});
    }
    if(creating&&(params.method==='session/create'||result.status==='accepted'))draft=marker;
    if(draft && message.sessionId===sessionId && (params.method==='session/send'||
      params.method==='session/goal'&&result.startedTurn||
      params.method==='v4/command'&&['sendText','sendGoalCommand'].includes(message.type)&&result.status==='accepted')){
     draft=undefined;
     await saveState(runtime,{sessionId});
    }
    return result;
   });
  }
  if(method==='natsum/host/bind-session'){
   sessionId=params.sessionId;importedSession=Boolean(params.importedHistory||importedSession);
   return saveState(runtime,{sessionId,draft,...(importedSession?{nativeImported:true}:{})})
    .then(()=>captureNativeView()).then(()=>rpc.call('session/subscribe',{sessionId,deliveryKind:'desktop-continuous',includeSnapshot:false}));
  }
  if(method==='natsum/host/adopt'){
   adoptBinding(params);
   // 子智能体子会话在运行期内不进入 ready 态，session/subscribe 会被生命周期门
   // 挡住；其事件已经沿父会话流投递，订阅失败不阻断认领本身。
   return rpc.call('session/subscribe',{sessionId:params.nativeSessionId,deliveryKind:'desktop-continuous',includeSnapshot:false})
    .catch(error=>{
     if(params.subagent)childMirrors.set(params.nativeSessionId,{...params.subagent,requestId:params.requestId});
     return {adopted:true,subscribeError:String((error&&error.message)||error)};
    });
  }
  if(['session/create','session/resume','session/send','session/compact'].includes(method))throw Error('Use the owned native turn API for this operation');
  if(method==='v4/command')restrictV4(params,runtime);
  return rpc.call(method,params);
 }});
 if(runtime.operation!=='control'){
 const mode=permissionMode(runtime);
 let create=!state.sessionId&&!runtime.nativeSessionId;
 if(!create&&state.draft?.workspacePath===nativeWorkspace&&state.sessionId===sessionId&&
    !runtime.nativeWorktree&&!runtime.nativeProfileOwner&&!state.nativeImported&&!state.visibleFingerprints?.length){
  // session/list with explicit IDs reads the CLI's own durable store. Never
  // infer absence from a resume error (e.g. an invalid workspace lineage).
  // session/create also rejects a soft-deleted or concurrently created ID.
  const stored=await rpc.call('session/list',{sessionIds:[sessionId]});
  create=stored.sessions.length===0;
 }
 if(create){
  const {workspacePath,...restored}=state.draft?emptyDraft(state.draft,nativeWorkspace)??{}:{};
  const message=legacyCreate({sessionId,workspace,model:{providerId:'natsum',modelId:data.model,options:runtime.modelOptionValues??{reasoningLevel:data.reasoning_effort??'none'}},
   mode,persistence:runtime.persistence??'immediate',titleGenerationEnabled:false,dynamicWorkflowEnabled:true,dynamicWorkflowMode:'alwaysOn',
   thoughtLevel:data.reasoning_effort??'none',...(runtime.importedHistory?{importedHistory:runtime.importedHistory}:{}),...restored});
  draft=emptyDraft(message,nativeWorkspace);
  await rpc.call('session/create',restrictTools({...message,mcpServers},runtime));
 }else await rpc.call('session/resume',restrictTools({sessionId,workspace,mcpServers,dynamicWorkflowEnabled:true,dynamicWorkflowMode:'alwaysOn'},runtime));
 await restoreMode(sessionId,runtime);
 // The CLI starts MCP asynchronously. Its native draft preview waits for
 // this session's actual registry, unlike mcp/list which opens a different
 // connection. Do this only when the host file-change channel is permitted.
 if(create&&process.env.NATSUM_KERNEL_MCP_URL&&(runtime.permission==='workspace-write'||manualApproval(runtime))){
  await rpc.call('v4/conversation/contextComposition',{sessionId});
 }
 importedSession=Boolean(runtime.importedHistory||state.nativeImported);
 await saveState(runtime,{sessionId,draft,...(importedSession?{nativeImported:true}:{})});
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
  await rpc.call('session/resume',restrictTools({sessionId,workspace:{workspacePath:nativeWorkspace,workspaceKey:nativeWorkspace},mcpServers:Object.entries(nativeMcpServers()).map(([name,s])=>({name,...s,headers:[],alwaysLoad:true})),dynamicWorkflowEnabled:true,dynamicWorkflowMode:'alwaysOn'},runtime));
  await restoreMode(sessionId,runtime);
  await saveState(runtime,{sessionId});
  await rpc.call('session/subscribe',{sessionId,deliveryKind:'desktop-continuous',includeSnapshot:false});
 }
 if(['initialize','control'].includes(runtime.operation)||!admitActorTurn()){emit({kind:'done'});actorReady();continue;}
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
  const nativeWorkspace=runtime.nativeWorkspacePath??runtime.workspace;
  const modelSelection={providerId:'natsum',modelId:data.model,options:runtime.modelOptionValues??{reasoningLevel:data.reasoning_effort??'none'}};
  const last=compact?'':data.messages.at(-1).content;
  const workflow=!compact&&!runtime.parentWorkflowSession&&/^\s*\/workflow\s/i.test(last);
  const user=compact?undefined:prompt(data,!state.sessionId);
  const body=compact?undefined:[instructions(data),confinedWindows&&
   'In this restricted Windows session Bash runs non-interactive Windows PowerShell without profiles. Use PowerShell syntax.',
   workflow?user.slice(0,-last.length)+last.replace(/^\s*\/workflow\s+/i,''):user].filter(Boolean).join('\n\n');
  // Gloom expands its native command only at the start of the prompt.
  const content=workflow?'/workflow '+body:body;
  const workspace={workspacePath:nativeWorkspace,workspaceKey:nativeWorkspace};
  const attachments=compact?[]:await uploadImages(data.nativeImages,workspace);
  // The legacy session/send silently strips GenUI metadata. The original V4
  // command keeps the source and bounded model state separate from the text.
  const operation=compact?rpc.call('session/compact',{sessionId,inputId:ownedRequestId,instructions:compact[1]}):
   (attachments.length||runtime.genUiInput||runtime.browserAmbientContext||runtime.toolDisallowlist)?rpc.call('v4/command',{
    workspace,sessionId,
    commandId:ownedRequestId,clientId:'natsum',type:'sendText',issuedAt:Date.now(),
    payload:{text:content,modelSelection,requestedDelivery:'startNow',...runtime.genUiInput,
     ...(attachments.length?{attachments}:{}),
     ...(runtime.toolDisallowlist?{toolDisallowlist:runtime.toolDisallowlist}:{}),
     ...(runtime.browserAmbientContext?{browserAmbientContext:runtime.browserAmbientContext,inputOrigin:'desktop'}:{})},
   }).then(ack=>{
    if(ack.status!=='accepted'||ack.result?.type!=='inputAccepted')throw Error(ack.message??ack.reasonCode??'ZCode did not accept the structured input');
   }):rpc.call('session/send',{sessionId,inputId:ownedRequestId,queryId:ownedRequestId,modelSelection,content});
  // Native terminals release even an RPC whose acknowledgment is missing.
  operation.catch(()=>{});await Promise.race([operation,ended]);await ended;
  if(draft&&!compact){draft=undefined;await saveState(runtime,{sessionId});}
  if(compact)emit({kind:'native',executor:'zcode',operation:'compact',result:{status:'success'}});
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
