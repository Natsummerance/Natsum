// Original Cordis admission/header hooks; this adapter never drives a turn.
export function installNativeAdmission(ctx){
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
      parentSessionId:agent.session.header.parentSession,turn:payload.turn,step:payload.step})});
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
 return {bind,dispose(){offHeaders();offStep();offTurn();bindings.clear();admitted.clear();}};
}
