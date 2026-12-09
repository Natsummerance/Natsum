// Full DSH SDK profile: native plugins, tools, persistence, compaction and permissions.
import {spawn} from 'node:child_process';
import {existsSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {requests,actorMode,actorControls,actorReady,emit,loadState,saveState,prompt,instructions,tool,rpcProcess,question,choosePermission,waitForNativeIdle} from '../native-runtime.mjs';
const local=fileURLToPath(new URL('./node_modules/@deepseek-ai/dsh/lib/bin.js',import.meta.url));
const cli=process.env.NATSUM_DSH_CLI??(existsSync(local)?local:fileURLToPath(new URL('../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js',import.meta.url)));
let child,rpc,sessionId,resolveTurn,rejectTurn,failure,activeJobs=[];
try{
 for await(const data of requests()){
 try{
 const {runtime}=data,state=await loadState(runtime);
 if(!child){
 sessionId=state.sessionId??runtime.sessionId;
 const env={...process.env,NODE_PATH:fileURLToPath(new URL('./node_modules',import.meta.url)),HOME:runtime.profile,DSH_HOME:runtime.profile+'/dsh',NATSUM_MODEL:data.model,NATSUM_MAIN_CONTEXT_TOKENS:String(data.limits?.contextWindow??262144),NATSUM_DSH_PRESET:runtime.preset??'standard',NATSUM_DSH_PLAN:runtime.planMode?'1':'0',DSH_PERMISSION_MODE:runtime.permission,NATSUM_MAX_OUTPUT_TOKENS:String(data.max_tokens??data.limits?.maxOutputTokens??65536)};
 child=spawn(process.execPath,[cli,'--profile','sdk','--patch',fileURLToPath(new URL('./presets.patch.yml',import.meta.url)),...['standard','ptc','minimal','cordis'].flatMap(p=>['--patch',fileURLToPath(new URL('../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-web-app/presets/'+p+'.patch.yml',import.meta.url))]),'--patch',fileURLToPath(new URL('./natsum.patch.yml',import.meta.url))],{cwd:runtime.workspace,env,stdio:['pipe','pipe','pipe']});child.stderr.on('data',chunk=>{if(process.env.NATSUM_NATIVE_DEBUG==='1')process.stderr.write(chunk);});
 const names=new Map();
 rpc=rpcProcess(child,(method,p)=>{
  emit({kind:'native',executor:'dsh',method,params:p});
  if(method==='session.query.completed'&&p.finishReason==='error')failure=p.finalResponse??'Native command failed';
  if(method==='natsum/jobs'){activeJobs=p.jobs??[];emit({kind:'background',scope:'actor',active:activeJobs.length>0,count:activeJobs.length});return;}
  if(method!=='session.event')return;
  const e=p.event,d=e?.data??{};
  if(e?.type==='assistant/message'){
   for(const b of d.message?.content??[]){if(b.type==='text')emit({kind:'text',text:b.text});if(b.type==='reasoning')emit({kind:'reasoning',text:b.text});}
   const u=d.usage;if(u)emit({kind:'usage',usage:{prompt_tokens:(u.inputTokens??0)+(u.cacheReadTokens??0)+(u.cacheWriteTokens??0),completion_tokens:u.outputTokens,cached_tokens:u.cacheReadTokens,total_tokens:u.totalTokens}});
  }
  if(e?.type==='tool/call'){names.set(d.callId,d.name);tool(d.callId,d.name,'running','',{input:d.arguments});}
  if(e?.type==='tool/result')tool(d.callId,names.get(d.callId)??'native_tool',d.isError?'failed':'succeeded',JSON.stringify(d.content??d));
  if(e?.type==='command/done'&&d.kind==='error')failure=d.text??'Native command failed';
  if(e?.type==='turn/end'&&p.sessionId===sessionId){if(d.reason?.kind==='completed')resolveTurn?.();else {failure='Native DSH turn: '+d.reason?.kind;rejectTurn?.(Error(failure));}}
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
 if(state.sessionId)await rpc.call('session/resume',{sessionId,permissionMode:runtime.permission});
 await saveState(runtime,{sessionId});
 actorControls({cancel:()=>child.kill('SIGUSR2'),shutdown:()=>rpc.call('shutdown')});
 for(const sig of ['SIGTERM','SIGINT'])process.once(sig,()=>{void rpc.call('shutdown').finally(()=>child.kill('SIGTERM'));});
 }
 failure=undefined;const ended=new Promise((resolve,reject)=>{resolveTurn=resolve;rejectTurn=reject;});ended.catch(()=>{});
 const initial=data.messages.at(-1).content.trim().startsWith('/')?data.messages.at(-1).content:[instructions(data),prompt(data,!state.sessionId)].filter(Boolean).join('\n\n');
 const receipt=await rpc.call('session/query',{sessionId,contentBlocks:[{type:'text',text:initial}]});
 if(actorMode){if(receipt.kind==='prompt')await ended;else await rpc.call('session/wait',{sessionId});}
 else {await rpc.call('session/wait',{sessionId});await waitForNativeIdle(async()=>{await rpc.call('session/wait',{sessionId});return activeJobs.length===0;});}
 if(failure)throw Error(failure);emit({kind:'done'});
 }catch(error){emit({kind:'error',message:'DSH SDK: '+error.message});if(!actorMode){process.exitCode=1;break;}}
 actorReady();
 }
}finally{if(rpc){try{await rpc.call('shutdown');}catch{}rpc.close();}child?.kill('SIGTERM');}
