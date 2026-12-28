// Codex app-server owns native tools, sandbox approvals, persistent threads and compaction.
import {hostActions,knowledgeReads,manualApproval,spawnGuarded} from '../native-runtime.mjs';
import {fileURLToPath} from 'node:url';
import {modelProtocol,requests,actorMode,actorControls,actorReady,admitActorTurn,emit,loadState,saveState,prompt,instructions,tool,rpcProcess,mcpServers,waitForNativeIdle} from '../native-runtime.mjs';
import {codexAgents,codexCommands,codexInput,goalRun,reviewTarget,steer} from './session-controls.mjs';
import {codexRequest,codexItemState} from './requests.mjs';
import {ccSwitchTarget,ccSwitchProfile} from '../native-cc-switch.mjs';
const triple=process.platform==='win32'?'x86_64-pc-windows-msvc':
 process.platform==='darwin'?(process.arch==='arm64'?'aarch64-apple-darwin':'x86_64-apple-darwin'):(process.arch==='arm64'?'aarch64-unknown-linux-musl':'x86_64-unknown-linux-musl');
const binary=process.env.NATSUM_CODEX_BINARY??fileURLToPath(new URL(`./node_modules/@openai/codex-${process.platform}-${process.arch}/vendor/${triple}/bin/codex${process.platform==='win32'?'.exe':''}`,import.meta.url));
let child,rpc,threadId,turnId,finish,fail,backgroundTimer,goalDriver,requestId,inTurn=false,reviewText=false,reviewExited=false,reviewing=false;
try{
 for await(const data of requests()){
 try{
 goalDriver?.dispose();goalDriver=undefined;requestId=data.requestId;reviewText=false;reviewExited=false;reviewing=false;
 const runtime={...data.runtime};
 if(runtime.planMode)runtime.permission='read-only';
 const manual=manualApproval(runtime);
 const guardedPlatform=process.platform==='linux'||process.platform==='win32';
 const filesOnly=guardedPlatform&&process.env.NATSUM_FILE_TOOLS_ONLY==='1'&&runtime.permission!=='danger-full-access';
 const managed=guardedPlatform&&process.env.NATSUM_WORKSPACE_SANDBOX==='1'&&!filesOnly&&runtime.permission!=='danger-full-access';
 runtime.hostFileToolsOnly=filesOnly;
 const previous=await loadState(runtime);inTurn=runtime.operation!=='initialize';turnId=undefined;
 let ended=new Promise((resolve,reject)=>{finish=resolve;fail=reject;});ended.catch(()=>{});
 if(!child){
 // cc-switch: the persisted provider target decides where this kernel sends model traffic.
 const cc=ccSwitchTarget('codex');
 const args=['app-server','--stdio'];
 const servers=mcpServers();
 // The local Responses relay does not implement server-side web_search.
 // Offer the direct Natsum tools there. The user's explicit official or
 // third-party cc-switch route retains the CLI's own search settings.
 const localWeb=cc.mode==='relay'&&!!servers.natsum_web;
 const providerConfig=cc.mode==='official'?{}:{model_provider:'natsum','model_providers.natsum.name':'Natsum','model_providers.natsum.env_key':'NATSUM_OPENAI_API_KEY','model_providers.natsum.wire_api':'responses','model_providers.natsum.supports_websockets':false,'model_providers.natsum.supports_standalone_web_search':!localWeb,'model_providers.natsum.request_max_retries':0,'model_providers.natsum.stream_max_retries':0};
 let base='',childEnv={};
 if(cc.mode==='relay'){
  base=modelProtocol(runtime,{defaultApi:'openai-responses',supported:['openai-responses']}).baseURL;
  const key=process.env.NATSUM_OPENAI_API_KEY;
  if(!/^http:\/\/127\.0\.0\.1:\d+\/v1$/.test(base)||!key)throw Error('Invalid relay');
  providerConfig['model_providers.natsum.base_url']=base;
 }else if(cc.mode==='custom'){
  if(!/^https?:\/\//.test(cc.baseUrl))throw Error('Invalid cc-switch provider');
  base=cc.baseUrl.endsWith('/v1')?cc.baseUrl:cc.baseUrl+'/v1';
  providerConfig['model_providers.natsum.base_url']=base;
  // 免密的自定义服务绝不能收到宿主私有中转密钥。
  childEnv={NATSUM_OPENAI_API_KEY:cc.apiKey||undefined};
  if(!cc.apiKey)delete providerConfig['model_providers.natsum.env_key'];
 }
 ccSwitchProfile('codex',runtime.profile,cc,base,cc.mode==='relay'?process.env.NATSUM_OPENAI_API_KEY:cc.apiKey);
 const config={'features.goals':true,...(typeof runtime.teamEnabled==='boolean'?{'agents.enabled':runtime.teamEnabled,...(!runtime.teamEnabled?{'features.multi_agent_v2':false}:{})}:{}),...(Number.isSafeInteger(data.limits?.contextWindow)?{model_context_window:data.limits.contextWindow}:{}),...providerConfig,model:data.model,web_search:localWeb?'disabled':'live',...Object.fromEntries(Object.entries(servers).flatMap(([name,server])=>[['mcp_servers.'+name+'.url',server.url],['mcp_servers.'+name+'.required',true]])),'analytics.enabled':false,'feedback.enabled':false,check_for_update_on_startup:false};
 // Keep the private TMPDIR provided by the host. A second Seatbelt would
 // prevent the Codex app-server's own sandbox from starting on macOS.
 if(runtime.permission==='workspace-write')config['sandbox_workspace_write.exclude_slash_tmp']=true;
 if(process.platform==='win32'&&!managed&&runtime.permission!=='danger-full-access')config['windows.sandbox']='unelevated';
 // Only the built-in host methods do their own per-turn approval.
 if(servers.natsum_host)for(const name of ['request_file_change',...knowledgeReads,...hostActions])
  config['mcp_servers.natsum_host.tools.'+name+'.approval_mode']='approve';
 const fallbackNames={workspace_list_files:'ListFiles',workspace_read_file:'Read',workspace_search_files:'Grep',
  workspace_write_file:'Write',workspace_edit_file:'Edit',workspace_make_directory:'MakeDirectory'};
 if(filesOnly){
  // The host could not establish a write scope. Keep the thread's
  // native read-only policy and let the host check each exact file action.
  config['features.shell_tool']=false;
  if(servers.natsum_host)for(const name of Object.keys(fallbackNames))
   config['mcp_servers.natsum_host.tools.'+name+'.approval_mode']='approve';
 }
 if(localWeb)for(const name of ['web_search','web_fetch'])config['mcp_servers.natsum_web.tools.'+name+'.approval_mode']='approve';
 if(manual&&!filesOnly&&!managed){
  // 只允许命令写工作区与当前会话的临时目录。Windows 的非提权
  // 受限令牌不支持 deny-read，不能提交这种规则，否则线程无法启动。
  config.default_permissions='natsum_manual';
  const profileRule=process.platform==='win32'?'':','+JSON.stringify(runtime.profile)+'="deny"';
  args.push('-c','permissions.natsum_manual.filesystem={":root"="read",":workspace_roots"="write",":tmpdir"="write"'+profileRule+'}');
 }
 for(const[k,v]of Object.entries(config))args.push('-c',k+'='+JSON.stringify(v));
 child=spawnGuarded(binary,args,{cwd:runtime.workspace,env:{...process.env,...childEnv,CODEX_HOME:runtime.profile},stdio:['pipe','pipe','pipe']});child.stderr.resume();

 const activeThreads=new Set();
 // Gloom and Dumps render known tool families; a raw command line as tool name
 // falls into the unknown fallback card. Map Codex items to stable identities.
 const identity=item=>{
  const type=item.type;
  if(type==='commandExecution'){const command=Array.isArray(item.command)?item.command.join(' '):String(item.command??'');return{name:'Bash',input:{command},summary:command};}
  if(type==='fileChange'){const paths=Array.isArray(item.changes)?item.changes.map(c=>c.path).filter(Boolean):Object.keys(item.changes??{});return{name:'ApplyPatch',input:{changes:item.changes??{}},summary:paths.join(', ')||'file change'};}
  if(filesOnly&&type==='mcpToolCall'&&item.server==='natsum_host'&&Object.hasOwn(fallbackNames,item.tool))
   return {name:fallbackNames[item.tool],input:item.arguments??{},summary:item.arguments?.path??item.arguments?.query??item.tool};
  if(type==='mcpToolCall')return{name:`mcp__${item.server??'mcp'}__${item.tool??'tool'}`,input:item.arguments??{},summary:item.tool??'mcp tool'};
  if(type==='dynamicToolCall')return{name:item.tool??'dynamic_tool',input:item.arguments??{},summary:item.tool??'dynamic tool'};
  if(type==='collabAgentToolCall'){
    const child=item.receiverThreadIds?.[0],prompt=item.prompt??'';
    const spawning=['spawnAgent','spawn_agent'].includes(item.tool);
    return {name:spawning?'Agent':String(item.tool??'agent_control'),summary:prompt||item.tool,
      input:{description:prompt,prompt,subagent_type:item.agentType??'Codex',...(child?{childSessionId:child}:{})}};
  }
  // Codex 的终态 plan item 携带计划正文，按 Gloom 计划工具行契约呈现。
  if(type==='plan')return{name:'ExitPlanMode',input:{plan:item.text??''},summary:'计划'};
  if(type==='imageView')return{name:'view_image',input:{path:item.path??''},summary:item.path??'image'};
  if(type==='webSearch')return{name:'WebSearch',input:{query:item.query??''},summary:item.query??'web search'};
  const name=item.command??item.tool??type??'tool';
  return{name:String(name),input:{},summary:String(name)};
 };
 const observe=async()=>{
  let count=0;const loaded=await rpc.call('thread/loaded/list',{});
  for(const id of loaded.data??[]){const jobs=await rpc.call('thread/backgroundTerminals/list',{threadId:id});count+=jobs.data?.length??0;}
  count+=[...activeThreads].filter(id=>id!==threadId||!inTurn).length;
  emit({kind:'background',scope:'actor',active:count>0,count});
 };
 let observing=false;
 if(actorMode)backgroundTimer=setInterval(()=>{if(observing)return;observing=true;void observe().catch(()=>{}).finally(()=>{observing=false;});},500);
 let agents;
 const patches=new Map(),patchKey=(p,id)=>JSON.stringify([p.threadId,p.turnId,id]);
 rpc=rpcProcess(child,(method,p)=>{
  const root=!p.threadId||p.threadId===threadId;
  if(!root)agents?.event(method,p);
  if(root&&inTurn)goalDriver?.event(method,p);
  if(method==='turn/started'){activeThreads.add(p.threadId);if(root&&inTurn)turnId=p.turn?.id??turnId;}
  if(method==='thread/status/changed'){if(p.status?.type==='active')activeThreads.add(p.threadId);else activeThreads.delete(p.threadId);}
  if(root&&method==='item/agentMessage/delta'){reviewText=true;emit({kind:'text',text:p.delta});}
  else if(root&&(method==='item/reasoning/summaryTextDelta'||method==='item/reasoning/textDelta'))emit({kind:'reasoning',text:p.delta});
  else if(method==='item/started'||method==='item/completed'){
   const i=p.item??{};
   if(i.type==='fileChange'){
    const key=patchKey(p,i.id);
    if(method==='item/started')patches.set(key,i.changes);
    else patches.delete(key);
   }
   if(root && reviewing && i.type==='exitedReviewMode' && method==='item/completed'){
     // Inline review opens a nested turn. Its terminal id can differ
     // from review/start. Only accept it after the root exit marker.
     reviewExited=true;
     if(!reviewText && i.review){reviewText=true;emit({kind:'text',text:i.review});}
   }
   if(!['agentMessage','reasoning','userMessage','contextCompaction','enteredReviewMode','exitedReviewMode'].includes(i.type)){
    const known=identity(i);
    if(!(root&&method==='item/completed'&&agents?.spawned(p,known)))
     tool(i.id,known.name,codexItemState(method,i),i.aggregatedOutput??JSON.stringify(i),{summary:known.summary,input:known.input,...(!root?{childSessionId:p.threadId}:{})});
   }
  }else if(root&&method==='thread/tokenUsage/updated'){
   const u=p.tokenUsage?.total??p.tokenUsage?.last;if(u)emit({kind:'usage',scope:p.tokenUsage?.total?'session':'model-call',callId:p.tokenUsage?.total?p.threadId:(p.turnId??turnId),usage:{prompt_tokens:u.inputTokens,completion_tokens:u.outputTokens,cached_tokens:u.cachedInputTokens,total_tokens:u.totalTokens}});
  }else if(method==='turn/completed'){
   activeThreads.delete(p.threadId);
   if(!goalDriver&&inTurn&&p.threadId===threadId&&(!turnId||turnId===p.turn?.id||reviewing&&reviewExited)){if(p.turn?.status==='completed')finish();else fail(Error(p.turn?.error?.message??'Native turn '+p.turn?.status));}
  }else if(root&&inTurn&&method==='error'&&!p.willRetry)fail(Error(p.error?.message??'Native error'));
  emit({kind:'native',executor:'codex',method,params:p});
 },(method,p)=>codexRequest(method,p,runtime,patches.get(patchKey(p,p.itemId))));
 agents=codexAgents(rpc,()=>threadId,(agent,state,result,stopControl)=>{
  const {taskId,id,name,summary,input}=agent;
  tool(id,name,state,result,{summary,input,childSessionId:taskId,...(stopControl?{stopControl}:{})});
  if(state==='running')emit({kind:'background',scope:'actor',active:true,count:Math.max(activeThreads.size-(inTurn?1:0),1)});
 });
 child.once('exit',code=>fail(Error('Codex app-server exited '+code)));
 await rpc.call('initialize',{clientInfo:{name:'natsum',title:'Natsum',version:'0.2.0'},capabilities:{experimentalApi:true}});rpc.notify('initialized');
 const sandbox=runtime.permission==='danger-full-access'?'danger-full-access':runtime.permission==='workspace-write'?'workspace-write':'read-only';
 const params={model:data.model,...(cc.mode==='official'?{}:{modelProvider:'natsum'}),cwd:runtime.workspace,
   approvalPolicy:manual?'untrusted':runtime.permission==='danger-full-access'?'never':'on-request',
   ...(filesOnly||managed?{sandbox:'read-only'}:manual?{permissions:'natsum_manual'}:{sandbox}),...(instructions(data)?{developerInstructions:instructions(data)}:{})};
 const state=previous.sessionId&&!previous.draft?await rpc.call('thread/resume',{...params,threadId:previous.sessionId}):await rpc.call('thread/start',{...params,ephemeral:false});
 threadId=state.thread.id;
 // A prewarmed thread has no durable rollout before its first accepted turn.
 await saveState(runtime,{sessionId:threadId,draft:!previous.sessionId||previous.draft===true});
 actorControls({cancel:async()=>{
  if(!inTurn)return;
  const original=turnId;
  try{if(goalDriver)await goalDriver.cancel();}
  finally{if(inTurn&&original&&original===turnId)await rpc.call('turn/interrupt',{threadId,turnId:original});}
 },shutdown:()=>{rpc.close();child.kill('SIGTERM');},request:(method,params)=>{
  if(method==='natsum/steer')return steer(rpc,{threadId,turnId:inTurn?turnId:null,requestId},params);
  if(method==='natsum/subagent/stop')return agents.stop(params);
  if(method==='natsum/availableCommands')return codexCommands(rpc,runtime.workspace);
  if(method==='natsum/goal/show')return rpc.call('thread/goal/get',{threadId});
  if(method==='natsum/goal/pause')return rpc.call('thread/goal/set',{threadId,origin:'user',status:'paused'});
  if(method==='natsum/goal/clear')return rpc.call('thread/goal/clear',{threadId,origin:'user'});
  if(method==='thread/settings/update'&&['approvalPolicy','approvalsReviewer','sandboxPolicy','permissions',
    'collaborationMode','cwd','environments'].some(key=>params[key]!=null))
   throw Error('请通过会话权限和计划开关切换 Codex 模式');
  if(['turn/start','turn/steer','thread/start','thread/resume','thread/compact/start','thread/goal/set','thread/goal/clear','review/start'].includes(method))throw Error('Use the owned native turn API for this operation');
  return rpc.call(method,params);
 }});
 }
 if(runtime.operation==='initialize'||!admitActorTurn()){inTurn=false;emit({kind:'done'});actorReady();continue;}
 const settled=async()=>{if(!actorMode)await waitForNativeIdle(async()=>{const loaded=await rpc.call('thread/loaded/list',{});for(const id of loaded.data??[]){const result=await rpc.call('thread/backgroundTerminals/list',{threadId:id});if(result.data?.length)return false;}return true;});};
 const compact=/^\/compact(?:\s+([\s\S]*))?$/.exec(data.messages.at(-1).content.trim());
 const review=reviewTarget(data.messages.at(-1).content);
 reviewing=Boolean(review)&&!runtime.codexGoal;
 // thread/resume 恢复上次的协作模式。关闭计划后省略该字段会让 CLI
 // 继续按计划模式执行。只在实际接纳的回合设置，预热和只读查询不改线程。
 const collaborationMode={mode:runtime.planMode?'plan':'default',
  settings:{model:data.model,reasoning_effort:data.reasoning_effort??null,developer_instructions:null}};
 // 这些原生命令不经过 turn/start，沿用同一个线程配置，不额外发送提示。
 if(runtime.codexGoal||compact||review)await rpc.call('thread/settings/update',{threadId,collaborationMode});
 if(runtime.codexGoal){
  goalDriver=goalRun(rpc,threadId,finish,fail);
  try{
   await goalDriver.start(runtime.codexGoal);
   if(!previous.sessionId||previous.draft)await saveState(runtime,{sessionId:threadId});
   await ended;await settled();inTurn=false;emit({kind:'done'});
  }finally{goalDriver.dispose();goalDriver=undefined;}
 }else if(compact){await rpc.call('thread/compact/start',{threadId});await ended;await settled();emit({kind:'text',text:'Codex 原生上下文压缩已完成。'});inTurn=false;emit({kind:'done'});}
 else {
 const turn=review?await rpc.call('review/start',{threadId,delivery:'inline',target:review}):await rpc.call('turn/start',{
  // The host has already confined this process and all children. Ask
  // Codex to use its native external-sandbox mode only in that case.
  ...(managed?{sandboxPolicy:{type:'externalSandbox',networkAccess:'enabled'}}:{}),
  threadId,collaborationMode,input:await codexInput(rpc,data,!previous.sessionId||previous.draft===true,prompt),
  ...(data.reasoning_effort?{effort:data.reasoning_effort}:{})});
 turnId=turn.turn.id;
 if(!previous.sessionId||previous.draft)await saveState(runtime,{sessionId:threadId});
 if(!actorMode)for(const sig of ['SIGTERM','SIGINT'])process.once(sig,()=>{void rpc.call('turn/interrupt',{threadId,turnId}).finally(()=>{rpc.close();child.kill('SIGTERM');});});
 await ended;await settled();inTurn=false;emit({kind:'done'});
 }
 }catch(error){inTurn=false;emit({kind:'error',message:'Codex app-server: '+error.message});if(!actorMode){process.exitCode=1;break;}}
 actorReady();
 }
}finally{clearInterval(backgroundTimer);rpc?.close();child?.kill('SIGTERM');}
