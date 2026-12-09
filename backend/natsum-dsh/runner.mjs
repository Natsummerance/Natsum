// Full DSH SDK profile: native plugins, tools, persistence, compaction and permissions.
import {spawn} from 'node:child_process';
import {existsSync} from 'node:fs';
import {dshPackageFile} from './dsh-dependencies.mjs';
import {fileURLToPath} from 'node:url';
import {modelProtocol,requestOrigin,bindOrigin,bindRequest,requests,actorMode,actorControls,actorReady,emit,loadState,saveState,prompt,instructions,tool,rpcProcess,question,choosePermission,waitForNativeIdle} from '../native-runtime.mjs';
const local=fileURLToPath(new URL('./node_modules/@deepseek-ai/dsh/lib/bin.js',import.meta.url));
const cli=process.env.NATSUM_DSH_CLI??(existsSync(local)?local:fileURLToPath(new URL('../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js',import.meta.url)));
let child,rpc,sessionId,resolveTurn,rejectTurn,failure,activeJobs=[],mainRequestId;
const remoteRoutes=new Map(),adopted=new Set(),remoteOwners=new Set(),sdkSessions=new Set();
try{
 for await(const data of requests()){
 try{
 const {runtime}=data,state=await loadState(runtime);mainRequestId=data.requestId;
 if(!child){
 sessionId=runtime.nativeSessionId??state.sessionId??runtime.sessionId;
 const protocol=modelProtocol(runtime,{supported:['openai-chat-completions','openai-responses','anthropic-messages','google-generative-ai']});
 const env={...process.env,NATSUM_MODEL_API:protocol.piApi,NATSUM_MODEL_BASE_URL:protocol.baseURL,NATSUM_MODEL_INPUT:JSON.stringify(runtime.modelConfig?.properties?.inputFormat?.supportsImage?['text','image']:['text']),NODE_PATH:fileURLToPath(new URL('./node_modules',import.meta.url)),HOME:runtime.profile,DSH_HOME:runtime.profile+'/dsh',NATSUM_MODEL:data.model,NATSUM_MAIN_CONTEXT_TOKENS:String(data.limits?.contextWindow??262144),NATSUM_DSH_PRESET:runtime.preset??'standard',NATSUM_DSH_PLAN:runtime.planMode?'1':'0',DSH_PERMISSION_MODE:runtime.permission,NATSUM_MAX_OUTPUT_TOKENS:String(data.max_tokens??data.limits?.maxOutputTokens??65536)};
 child=spawn(process.execPath,[cli,'--profile','sdk','--patch',dshPackageFile('@deepseek-ai/dsh-web-app','cordis.patch.yml'),'--patch',fileURLToPath(new URL('./presets.patch.yml',import.meta.url)),...['standard','ptc','minimal','cordis'].flatMap(p=>['--patch',dshPackageFile('@deepseek-ai/dsh-web-app','presets/'+p+'.patch.yml')]),'--patch',fileURLToPath(new URL('./natsum.patch.yml',import.meta.url))],{cwd:runtime.workspace,env,stdio:['pipe','pipe','pipe']});child.stderr.on('data',chunk=>{if(process.env.NATSUM_NATIVE_DEBUG==='1')process.stderr.write(chunk);});
 const names=new Map();
 rpc=rpcProcess(child,(method,p)=>{
  const nativeFrame={kind:'native',executor:'dsh',method,params:p,requestHint:remoteRoutes.get(p.sessionId)};
  const requestId=requestOrigin(nativeFrame);emit(nativeFrame);
  if(method==='session.query.completed'&&p.finishReason==='error')failure=p.finalResponse??'Native command failed';
  if(method==='natsum/jobs'){activeJobs=p.jobs??[];emit({kind:'background',scope:'actor',active:activeJobs.length>0,count:activeJobs.length});return;}
  if(method!=='session.event')return;
  const e=p.event,d=e?.data??{};
  const remote=remoteOwners.has(requestId);
  if(p.sessionId!==sessionId&&!remote)return;
  if(e?.type==='assistant/message'){
   for(const b of d.message?.content??[]){if(b.type==='text')emit({kind:'text',text:b.text,requestId});if(b.type==='reasoning')emit({kind:'reasoning',text:b.text,requestId});}
   const u=d.usage;if(u)emit({kind:'usage',requestId,scope:'model-call',callId:p.sessionId+':'+e.seq,usage:{prompt_tokens:(u.inputTokens??0)+(u.cacheReadTokens??0)+(u.cacheWriteTokens??0),completion_tokens:u.outputTokens,cached_tokens:u.cacheReadTokens,total_tokens:u.totalTokens}});
  }
  if(e?.type==='tool/call'){names.set(d.callId,d.name);tool(d.callId,d.name,'running','',{input:d.arguments,requestId});}
  if(e?.type==='tool/result')tool(d.callId,names.get(d.callId)??'native_tool',d.isError?'failed':'succeeded',JSON.stringify(d.content??d),{requestId});
  if(e?.type==='command/done'&&d.kind==='error')failure=d.text??'Native command failed';
  if(e?.type==='turn/end'&&adopted.has(requestId)){
   const completed=d.reason?.kind==='completed',cancelled=['user','cancelled','canceled','aborted'].includes(d.reason?.kind);
   emit({kind:completed||cancelled?'done':'error',requestId,...(cancelled?{cancelled:true}:{}),...(!completed&&!cancelled?{message:'Native DSH turn: '+d.reason?.kind}:{})});adopted.delete(requestId);
  }
  if(e?.type==='turn/end'&&p.sessionId===sessionId&&(!mainRequestId||requestId===mainRequestId)){if(d.reason?.kind==='completed')resolveTurn?.();else {failure='Native DSH turn: '+d.reason?.kind;rejectTurn?.(Error(failure));}}
 },async(method,p)=>{
  if(method==='approval/request'){const selected=await choosePermission({id:p.callId,name:p.toolName,summary:p.reason??p.toolName,preview:p,options:[{id:'allowed-once',label:'允许本次'},{id:'rejected',label:'拒绝'},{id:'cancelled',label:'取消'}]});return {outcome:selected??'cancelled'};}
  if(method==='user-question/ask'){
   const result=await question(p.questions.map(q=>({id:q.id,question:q.question,options:q.options?.map(o=>({id:o.label,label:o.label,description:o.description})),multiple:q.multiSelect,allowFreeText:q.intent?.kind!=='approval'})),p);
   if(result.cancelled)return {cancelled:true};
   return {answers:p.questions.map(q=>{const a=result.answers[q.id],values=Array.isArray(a)?a:[a],labels=new Set(q.options?.map(o=>o.label));return {id:q.id,selected:values.filter(v=>labels.has(v)),custom:values.filter(v=>!labels.has(v)).join('\n')};})};
  }
  throw Error('Unsupported DSH client request '+method);
 });
 await rpc.call('initialize',{cwd:runtime.workspace,provider:'natsum',model:data.model,approvalRequests:true,capabilities:{userQuestions:true},...(data.reasoning_effort?{reasoningEffort:data.reasoning_effort}:{}),maxTokens:Number(env.NATSUM_MAX_OUTPUT_TOKENS)});
 if(!runtime.nativeProfileOwner||runtime.nativeProfileOwner===runtime.sessionId){
  if(state.sessionId)await rpc.call('session/resume',{sessionId,permissionMode:runtime.permission});
  else await rpc.call('session/working-directory/get',{sessionId});
  sdkSessions.add(sessionId);
 }
 await saveState(runtime,{sessionId});
 actorControls({cancel:()=>rpc.call('natsum/remote/invoke',{namespace:'session',method:'cancel',args:{request:{sessionId}}}),shutdown:()=>rpc.call('shutdown'),request:async(method,params)=>{
  if(method==='natsum/host/adopt'){remoteRoutes.set(params.nativeSessionId,params.requestId);if(Number.isSafeInteger(params.turn))bindOrigin('dsh:'+params.nativeSessionId+':'+params.turn,params.requestId);if(params.adopted!==false){adopted.add(params.requestId);remoteOwners.add(params.requestId);}return {adopted:true};}
  if(['initialize','session/query'].includes(method))throw Error('Use the owned native turn API for this operation');
  return rpc.call(method,params);
 }});
 for(const sig of ['SIGTERM','SIGINT'])process.once(sig,()=>{void rpc.call('shutdown').finally(()=>child.kill('SIGTERM'));});
 }
 const targetSession=runtime.nativeSessionId??state.sessionId??runtime.sessionId;
 if(targetSession!==sessionId)sessionId=targetSession;
 await saveState(runtime,{sessionId});
 if(runtime.operation==='initialize'){emit({kind:'done'});actorReady();continue;}
 if(data.requestId)await rpc.call('natsum/remote/bind',{sessionId,requestId:data.requestId});
 failure=undefined;const ended=new Promise((resolve,reject)=>{resolveTurn=resolve;rejectTurn=reject;});ended.catch(()=>{});
 const initial=data.messages.at(-1).content.trim().startsWith('/')?data.messages.at(-1).content:[instructions(data),prompt(data,!state.sessionId)].filter(Boolean).join('\n\n');
 let receipt;
 if(sdkSessions.has(sessionId))receipt=await rpc.call('session/query',{sessionId,contentBlocks:[{type:'text',text:initial}]});
 else {
  // Web-created forks already have their writer in the original Session
  // Controller. Opening an SDK handle would acquire a conflicting writer.
  if(initial.trim().startsWith('/')){
   const result=await rpc.call('natsum/remote/invoke',{namespace:'commands',method:'execute',args:{agentId:sessionId,line:initial,submittedAttachments:[]}});
   if(!result.ok)throw Error(result.error?.message??'Original native command failed');
   if(result.value){receipt={kind:'command'};if(result.value.result?.kind==='error')throw Error(result.value.result.text);if(result.value.result?.text)emit({kind:'text',text:result.value.result.text});}
  }
  if(!receipt){const result=await rpc.call('natsum/remote/invoke',{namespace:'session',method:'prompt',args:{request:{sessionId,requestId:data.requestId,mode:'queue',content:[{type:'text',text:initial}]}}});if(!result.ok)throw Error(result.error?.message??'Original native prompt failed');receipt={kind:'prompt'};}
 }
 if(receipt.kind==='prompt')await ended;
 else if(sdkSessions.has(sessionId))await rpc.call('session/wait',{sessionId});
 if(!actorMode&&sdkSessions.has(sessionId))await waitForNativeIdle(async()=>{await rpc.call('session/wait',{sessionId});return activeJobs.length===0;});
 if(failure)throw Error(failure);emit({kind:'done'});
 }catch(error){emit({kind:'error',message:'DSH SDK: '+error.message});if(!actorMode){process.exitCode=1;break;}}
 actorReady();
 }
}finally{if(rpc){try{await rpc.call('shutdown');}catch{}rpc.close();}child?.kill('SIGTERM');}
