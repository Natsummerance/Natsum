import {choosePermission,question,workspacePath} from '../native-runtime.mjs';

// Preserve the original option labels on the wire. In DSH a missing custom
// value means "approved", whereas even an empty custom value means "revise".
export async function dshQuestion(params,context){
 const rows=params.questions.map(({id,header,question,detail,intent,options,multiSelect})=>({
  id,header,question,detail,intent,multiple:multiSelect,allowFreeText:intent?.kind!=='approval',
  options:options?.map(({label,description})=>({id:label,label,description})),
 }));
 const result=await question(rows,params,context);
 if(result.cancelled)return {cancelled:true};
 return {answers:rows.map(row=>{
  const answer=result.answers[row.id],values=Array.isArray(answer)?answer:[answer];
  const labels=new Set(row.options?.map(o=>o.id)),custom=values.filter(v=>!labels.has(v)).join('\n');
  return {id:row.id,selected:values.filter(v=>labels.has(v)),...(custom?{custom}:{})};
 })};
}

// 只拦截超过本轮上限的沙箱提权。SDK 和 Cordis 的 approval/request
// 都携带原生 approveEscalation 生成的审计原因，无需猜测第三方工具参数。
function exceedsPermission(reason,permission){
 const requested=/^escalate sandbox to ([^ :]+)(?:: | on )/.exec(reason??'')?.[1];
 return requested!==undefined&&permission!=='danger-full-access'&&
  !(permission==='workspace-write'&&requested==='workspace-write');
}

export async function dshApproval(params,context,permission=process.env.DSH_PERMISSION_MODE){
 if(exceedsPermission(params.reason,permission))return {outcome:'rejected'};
 const selected=await choosePermission({id:params.callId,name:params.toolName,summary:params.reason||params.toolName,
  detail:params.detail,preview:params,options:[{id:'allowed-once',label:'允许本次'},{id:'rejected',label:'拒绝'},{id:'cancelled',label:'取消'}]},context);
 return {outcome:selected??'cancelled'};
}

// DSH puts relay messages and completion notices into the parent's inbox.
// A late notice starts a separate native turn. Only trust the durable source
// on the actual messages, never words in a user-authored prompt.
function backgroundNotice(messages,session){
 if(session.header.origin==='subagent'||!messages.length)return;
 const sources=messages.map(message=>message.source);
 if(!sources.every(s=>s?.senderSessionId&&(
  s.kind==='subagent-settled'&&s.form==='notice'||s.kind==='agent-message'&&s.form==='relay'
 )))return;
 const workId=sources[0].senderSessionId;
 // Multiple children may be delivered together. This has no single workId.
 if(!sources.every(s=>s.senderSessionId===workId))return {};
 const reason=sources.findLast(s=>s.kind==='subagent-settled')?.stopReason;
 const status=reason==='completed'?'completed':reason==='aborted'?'killed':'failed';
 return {backgroundSource:'subagent',workId,...(reason?{subagentResult:{status}}:{})};
}

// Original Cordis admission/header hooks; this adapter never drives a turn.
export function installNativeAdmission(ctx){
 // 保留更严格的原生判定，不根据用户输入中的说明猜测这次操作的权限。
 // PTC 内部调用同样经过工具管线，这里只拦截真正要执行的副作用。
 const offManual=ctx.on('tools/pre-execute',async(exec,next)=>{
  const decision=await next();
  if(process.env.NATSUM_FILE_TOOLS_ONLY==='1'&&['bash','pwsh','write_stdin'].includes(exec.name))
   return {kind:'deny',reason:'Shell sandbox unavailable. Use the native file tools.'};
  const args=exec.arguments??{};
  if(exec.name==='str_replace_editor'&&args.command==='view')return decision;
  // DSH also treats every OS temp directory as writable. Narrow the model's
  // file operations to the explicitly selected root, including symlink parents.
  if(process.env.DSH_PERMISSION_MODE==='workspace-write'&&['edit','write','str_replace_editor'].includes(exec.name)){
   if(!await workspacePath(process.env.NATSUM_WORKSPACE??process.cwd(),args.file_path??args.path))
    return {kind:'deny',reason:'Outside the workspace. Request one exact file change with natsum_host request_file_change.'};
  }
  if(process.env.NATSUM_MANUAL_APPROVAL!=='1'||decision.kind!=='allow')return decision;
  if(!['bash','pwsh','edit','write','str_replace_editor','write_stdin'].includes(exec.name))return decision;
  return {kind:'ask',reason:String(args.command??args.file_path??args.path??exec.name)};
 });
 const bindings=new Map(),admitted=new Map();
 const relay=new URL(process.env.NATSUM_OPENAI_BASE_URL);
 const bind=({sessionId,requestId,nativeRequestId,turn})=>{
  if(typeof sessionId!=='string'||typeof requestId!=='string')throw Error('Invalid native request binding');
  bindings.set(sessionId,{requestId,nativeRequestId:nativeRequestId??requestId,turn});
  return {bound:true};
 };
 const offHeaders=ctx.on('llm-pi-ai/request-headers',(request,headers,next)=>{
  const result=next();
  if(!['natsum','natsum_auxiliary'].includes(request.provider))return result;
  if(new URL(request.baseURL).origin!==relay.origin)throw Error('Native request binding targets another relay');
  const binding=bindings.get(String(request.sessionId));
  if(binding)result.set('X-Natsum-Request-Id',binding.requestId);
  return result;
 });
 // 原生分支由 Web Controller 写入，没有 SDK handle。只接管已由 /remote-admit
 // 确认归属的交互，未绑定的远程请求仍由 Gateway 处理。
 const owner=request=>{
  const session=request.agent?.session;
  if(!session)return;
  const parent=session.header.origin==='subagent'&&session.header.parentSession;
  return (parent&&bindings.get(String(parent))||bindings.get(String(session.id)))?.requestId;
 };
 const offQuestion=ctx.on('user-questions/request',async(request,next)=>{
  const requestId=owner(request);
  if(!requestId)return next();
  const result=await dshQuestion({questions:request.questions,sessionId:String(request.agent.session.id),
   callId:request.wait?.callId},{requestId,signal:request.signal});
  if(result.cancelled){
   const {dshRequire}=await import('./dsh-dependencies.mjs');
   const {UserQuestionError}=await import(dshRequire.resolve('@deepseek-ai/dsh-user-questions'));
   throw new UserQuestionError('The user dismissed the question','ASK_CANCELLED');
  }
  return result;
 });
 const offApproval=ctx.on('approval/request',async(request,next)=>{
  if(exceedsPermission(request.reason,process.env.DSH_PERMISSION_MODE))return 'rejected';
  const requestId=owner(request);
  if(!requestId)return next();
  const {callId,toolName,reason,signal}=request;
  const result=await dshApproval({callId,toolName,reason},{requestId,signal});
  return result.outcome;
 });
 const offStep=ctx.on('agent/pre-step',async(payload,next)=>{
  if(process.env.NATSUM_NATIVE_ADOPTION_ENABLED!=='1')return next();
  if(payload.modelSelection.provider!=='natsum')return next();
  const {agent,modelSelection,signal}=payload,sessionId=String(agent.session.id);
  const inputs=payload.messages;
  const ids=inputs.filter(message=>typeof message.source?.rpcId==='string')
   .map(message=>String(message.source.rpcId));
  const prior=bindings.get(sessionId);
  // Subagent turns originate in the native ledger and may have no user RPC.
  // Keep that native identity distinct from the actual source RPC IDs above.
  const nativeRequestId=ids[0]??(prior&&(prior.turn===undefined||prior.turn===payload.turn)?prior.nativeRequestId:undefined)
   ??`native:${sessionId}:turn:${payload.turn}`;
  const key=sessionId+'\0'+payload.turn+'\0'+nativeRequestId;
  let pending=admitted.get(key);
  if(!pending){
   pending=(async()=>{
    const response=await fetch(new URL('/native/remote-admit',relay),{method:'POST',
     headers:{'Content-Type':'application/json',Authorization:'Bearer '+process.env.NATSUM_OPENAI_API_KEY},signal,
     body:JSON.stringify({sessionId,requestId:nativeRequestId,nativeRequestIds:ids,
      modelId:modelSelection.model,providerId:modelSelection.provider,reasoningEffort:modelSelection.reasoningEffort,
      cwd:agent.session.header.cwd,content:inputs.flatMap(message=>message.content),
      parentSessionId:agent.session.header.parentSession,sessionOrigin:agent.session.header.origin,
      originMeta:ids.length?undefined:backgroundNotice(inputs,agent.session),
      turn:payload.turn,step:payload.step})});
    const result=await response.json();
    if(!response.ok)throw Object.assign(Error(result.error?.message??'Native turn admission failed'),{code:result.error?.code});
    bind({sessionId,requestId:result.requestId,nativeRequestId,turn:payload.turn});
    return result;
   })();
   admitted.set(key,pending);
   void pending.catch(()=>admitted.delete(key));
  }
  await pending;signal.throwIfAborted();
  return next();
 });
 const offTurn=ctx.on('session/event',(session,event)=>{
  if(event.type==='turn/end'){
   const prefix=String(session.id)+'\0'+event.data.turn+'\0';
   for(const key of admitted.keys())if(key.startsWith(prefix))admitted.delete(key);
  }
 });
 return {bind,dispose(){offManual();offHeaders();offQuestion();offApproval();offStep();offTurn();bindings.clear();admitted.clear();}};
}
