// Codex app-server owns native tools, sandbox approvals, persistent threads and compaction.
import {spawn} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {modelProtocol,requests,actorMode,actorControls,actorReady,emit,loadState,saveState,prompt,instructions,approve,tool,rpcProcess,question,choosePermission,mcpServers,waitForNativeIdle} from '../native-runtime.mjs';
import {ccSwitchTarget,ccSwitchProfile} from '../native-cc-switch.mjs';
const binary=process.env.NATSUM_CODEX_BINARY??fileURLToPath(new URL(`./node_modules/@openai/codex-${process.platform}-${process.arch}/vendor/${process.platform==='darwin'?'aarch64-apple-darwin':'x86_64-unknown-linux-musl'}/bin/codex`,import.meta.url));
let child,rpc,threadId,turnId,finish,fail,backgroundTimer,inTurn=false;
try{
 for await(const data of requests()){
 try{
 const {runtime}=data,previous=await loadState(runtime);inTurn=true;
 let ended=new Promise((resolve,reject)=>{finish=resolve;fail=reject;});ended.catch(()=>{});
 if(!child){
 // cc-switch: the persisted provider target decides where this kernel sends model traffic.
 const cc=ccSwitchTarget('codex');
 const args=['app-server','--stdio'];
 const providerConfig=cc.mode==='official'?{}:{model_provider:'natsum','model_providers.natsum.name':'Natsum','model_providers.natsum.env_key':'NATSUM_OPENAI_API_KEY','model_providers.natsum.wire_api':'responses','model_providers.natsum.supports_websockets':false,'model_providers.natsum.supports_standalone_web_search':true,'model_providers.natsum.request_max_retries':0,'model_providers.natsum.stream_max_retries':0};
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
  if(cc.apiKey)childEnv={NATSUM_OPENAI_API_KEY:cc.apiKey};
 }
 ccSwitchProfile('codex',runtime.profile,cc,base,cc.mode==='relay'?process.env.NATSUM_OPENAI_API_KEY:cc.apiKey);
 // codex 0.174 自带 web_search（live=客户端实时检索）；standalone 能力对自定义
 // provider 打开。实跑不通时回退 'disabled' 并由 natsum_web MCP 兜底。
 const config={...(typeof runtime.teamEnabled==='boolean'?{'agents.enabled':runtime.teamEnabled,...(!runtime.teamEnabled?{'features.multi_agent_v2':false}:{})}:{}),...(Number.isSafeInteger(data.limits?.contextWindow)?{model_context_window:data.limits.contextWindow}:{}),...providerConfig,model:data.model,web_search:'live',...Object.fromEntries(Object.entries(mcpServers()).flatMap(([name,server])=>[['mcp_servers.'+name+'.url',server.url],['mcp_servers.'+name+'.required',true]])),'analytics.enabled':false,'feedback.enabled':false,check_for_update_on_startup:false};
 for(const[k,v]of Object.entries(config))args.push('-c',k+'='+JSON.stringify(v));
 child=spawn(binary,args,{cwd:runtime.workspace,env:{...process.env,...childEnv,CODEX_HOME:runtime.profile},stdio:['pipe','pipe','pipe']});child.stderr.resume();

 const itemNames=new Map(),activeThreads=new Set();
 // Gloom and Dumps render known tool families; a raw command line as tool name
 // falls into the unknown fallback card. Map Codex items to stable identities.
 const identity=item=>{
  const type=item.type;
  if(type==='commandExecution'){const command=Array.isArray(item.command)?item.command.join(' '):String(item.command??'');return{name:'Bash',input:{command},summary:command};}
  if(type==='fileChange'){const paths=Array.isArray(item.changes)?item.changes.map(c=>c.path).filter(Boolean):Object.keys(item.changes??{});return{name:'ApplyPatch',input:{changes:item.changes??{}},summary:paths.join(', ')||'file change'};}
  if(type==='mcpToolCall')return{name:`mcp__${item.server??'mcp'}__${item.tool??'tool'}`,input:item.arguments??{},summary:item.tool??'mcp tool'};
  if(type==='dynamicToolCall')return{name:item.tool??'dynamic_tool',input:item.arguments??{},summary:item.tool??'dynamic tool'};
  if(type==='collabAgentToolCall'){
    const child=item.receiverThreadIds?.[0],prompt=item.prompt??'';
    const spawning=['spawnAgent','spawn_agent'].includes(item.tool);
    return {name:spawning?'Agent':String(item.tool??'agent_control'),summary:prompt||item.tool,
      input:{description:prompt,prompt,subagent_type:item.agentType??'Codex',...(child?{childSessionId:child}:{})}};
  }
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
 if(actorMode)backgroundTimer=setInterval(()=>{void observe().catch(()=>{});},500);
 rpc=rpcProcess(child,(method,p)=>{
  if(method==='turn/started')activeThreads.add(p.threadId);
  if(method==='thread/status/changed'){if(p.status?.type==='active')activeThreads.add(p.threadId);else activeThreads.delete(p.threadId);}
  if(method==='item/agentMessage/delta')emit({kind:'text',text:p.delta});
  else if(method==='item/reasoning/summaryTextDelta'||method==='item/reasoning/textDelta')emit({kind:'reasoning',text:p.delta});
  else if(method==='item/started'||method==='item/completed'){
   const i=p.item??{};if(!['agentMessage','reasoning','userMessage','contextCompaction'].includes(i.type)){
    const known=identity(i);itemNames.set(i.id,known.name);tool(i.id,known.name,method==='item/started'?'running':i.status==='failed'?'failed':'succeeded',i.aggregatedOutput??JSON.stringify(i),{summary:known.summary,input:known.input});
   }
  }else if(method==='thread/tokenUsage/updated'){
   const u=p.tokenUsage?.total??p.tokenUsage?.last;if(u)emit({kind:'usage',scope:p.tokenUsage?.total?'session':'model-call',callId:p.tokenUsage?.total?p.threadId:(p.turnId??turnId),usage:{prompt_tokens:u.inputTokens,completion_tokens:u.outputTokens,cached_tokens:u.cachedInputTokens,total_tokens:u.totalTokens}});
  }else if(method==='turn/completed'){
   activeThreads.delete(p.threadId);
   if(p.threadId===threadId){if(p.turn?.status==='completed')finish();else fail(Error(p.turn?.error?.message??'Native turn '+p.turn?.status));}
  }else if(method==='error' && !p.willRetry)fail(Error(p.error?.message??'Native error'));
  emit({kind:'native',executor:'codex',method,params:p});
 },async(method,p)=>{
  if(method==='item/commandExecution/requestApproval'||method==='item/fileChange/requestApproval'){
   const decisions=p.availableDecisions??['accept','acceptForSession','decline','cancel'];
   const labels={accept:'允许本次',acceptForSession:'本会话内允许',decline:'拒绝',cancel:'取消',
     acceptWithExecpolicyAmendment:'允许并更新执行策略',rejectWithExecpolicyAmendment:'拒绝并更新执行策略'};
   const label=decision=>{
    if(typeof decision==='string')return labels[decision]??decision;
    for(const key of Object.keys(decision??{}))if(labels[key])return labels[key];
    return JSON.stringify(decision);
   };
   const selected=await choosePermission({id:p.itemId,name:method,summary:p.command??p.reason??method,preview:p,options:decisions.map((d,i)=>({id:String(i),label:label(d)}))});
   return {decision:selected===undefined?'cancel':decisions[Number(selected)]};
  }
  if(method==='item/tool/requestUserInput'){
   const result=await question((p.questions??[]).map(q=>({id:q.id,question:q.question,options:q.options?.map(o=>({id:o.label,label:o.label,description:o.description})),allowFreeText:!q.options?.length||q.isOther!==false})),p);
   return {answers:result.cancelled?{}:Object.fromEntries(Object.entries(result.answers).map(([id,a])=>[id,{answers:Array.isArray(a)?a:[a]}]))};
  }
  throw Error('Unsupported native client request: '+method);
 });
 child.once('exit',code=>fail(Error('Codex app-server exited '+code)));
 await rpc.call('initialize',{clientInfo:{name:'natsum',title:'Natsum',version:'0.2.0'},capabilities:{experimentalApi:true}});rpc.notify('initialized');
 const sandbox=runtime.permission==='danger-full-access'?'danger-full-access':runtime.permission==='workspace-write'?'workspace-write':'read-only';
 const params={model:data.model,...(cc.mode==='official'?{}:{modelProvider:'natsum'}),cwd:runtime.workspace,approvalPolicy:!runtime.approvalPrompts||runtime.permission==='danger-full-access'?'never':'on-request',sandbox,...(instructions(data)?{developerInstructions:instructions(data)}:{})};
 const state=previous.sessionId?await rpc.call('thread/resume',{...params,threadId:previous.sessionId}):await rpc.call('thread/start',{...params,ephemeral:false});
 threadId=state.thread.id;await saveState(runtime,{sessionId:threadId});
 actorControls({cancel:()=>turnId?rpc.call('turn/interrupt',{threadId,turnId}):undefined,shutdown:()=>{rpc.close();child.kill('SIGTERM');},request:(method,params)=>{
  if(['turn/start','thread/start','thread/resume','thread/compact/start'].includes(method))throw Error('Use the owned native turn API for this operation');
  return rpc.call(method,params);
 }});
 }
 if(runtime.operation==='initialize'){emit({kind:'done'});actorReady();continue;}
 const settled=async()=>{if(!actorMode)await waitForNativeIdle(async()=>{const loaded=await rpc.call('thread/loaded/list',{});for(const id of loaded.data??[]){const result=await rpc.call('thread/backgroundTerminals/list',{threadId:id});if(result.data?.length)return false;}return true;});};
 const compact=/^\/compact(?:\s+([\s\S]*))?$/.exec(data.messages.at(-1).content.trim());
 if(compact){await rpc.call('thread/compact/start',{threadId});await ended;await settled();emit({kind:'text',text:'Codex 原生上下文压缩已完成。'});inTurn=false;emit({kind:'done'});}
 else {
 const turn=await rpc.call('turn/start',{threadId,...(runtime.planMode?{collaborationMode:{mode:'plan',settings:{model:data.model,reasoning_effort:data.reasoning_effort??null,developer_instructions:null}}}:{}),input:[{type:'text',text:prompt(data,!previous.sessionId),text_elements:[]}],...(data.reasoning_effort?{effort:data.reasoning_effort}:{})});turnId=turn.turn.id;
 if(!actorMode)for(const sig of ['SIGTERM','SIGINT'])process.once(sig,()=>{void rpc.call('turn/interrupt',{threadId,turnId}).finally(()=>{rpc.close();child.kill('SIGTERM');});});
 await ended;await settled();inTurn=false;emit({kind:'done'});
 }
 }catch(error){emit({kind:'error',message:'Codex app-server: '+error.message});if(!actorMode){process.exitCode=1;break;}}
 actorReady();
 }
}finally{clearInterval(backgroundTimer);rpc?.close();child?.kill('SIGTERM');}
