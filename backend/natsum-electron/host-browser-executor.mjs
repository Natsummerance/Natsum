// A private transport attachment to the original physical Window Host executor.
// NativeBrowser owns actor/account selection, pending requests and timeouts.
// This attachment adds no browser state, engine, command queue or permissions.
import {randomUUID} from 'node:crypto';
import {encodeServiceWire,decodeServiceWire} from '../natsum-core/src/service-wire.mjs';

export function attachNatsumBrowserExecutor({owner,workspace,executor,hostCallbacks={},onError=console.error}){
 if(typeof executor?.list!=='function'||typeof executor?.execute!=='function')throw Error('Original physical BrowserControlMainBridge is required');
 const hostId=randomUUID(),leases=new Map(),retiring=new Map(),leaseSignals=new Map(),inflight=new Map();
 const handlers={list:params=>executor.list(params),execute:async(params,context)=>{
  const cancel=()=>{void executor.execute({...params,requestId:randomUUID(),command:{method:'cancelRequest',requestId:params.requestId}}).catch(onError);};
  context.signal.addEventListener('abort',cancel,{once:true});
  try{return await executor.execute(params);}finally{context.signal.removeEventListener('abort',cancel);}
 },...hostCallbacks};
 const allowed=new Set(['list','execute','ambient','appControl.openSession','topicResource.validate','topicResource.read','cuaState.report','cuaPip.lifecycle']);
 for(const [name,handler]of Object.entries(handlers))if(!allowed.has(name)||typeof handler!=='function')throw Error('Unknown original physical Host callback');
 let closed=false,generation=0,controller,restarting=Promise.resolve(),firstReady;
 const ready=new Promise(resolve=>{firstReady=resolve;});
 const call=(method,value,signal)=>owner.requestPrivate('browser.'+method,[value],signal);
 const unregister=lease=>{
  if(!lease||!leases.has(lease.leaseId))return Promise.resolve();
  if(retiring.has(lease.leaseId))return retiring.get(lease.leaseId);
  leaseSignals.get(lease.leaseId)?.abort();
  const pending=(async()=>{
   try{await call('unregister',lease,AbortSignal.timeout(5000));}catch(error){if(!closed)onError(error);}
   finally{leases.delete(lease.leaseId);retiring.delete(lease.leaseId);leaseSignals.delete(lease.leaseId);}
  })();
  retiring.set(lease.leaseId,pending);return pending;
 };
 const sleep=(milliseconds,signal)=>new Promise(resolve=>{
  if(signal.aborted){resolve();return;}
  const finish=()=>{clearTimeout(timer);signal.removeEventListener('abort',finish);resolve();};
  const timer=setTimeout(finish,milliseconds);signal.addEventListener('abort',finish,{once:true});
 });
 async function run(version,abort){
  let lease,reported=false;
  try{
   while(!closed&&version===generation){
    try{
     if(!lease){
      const value=await call('register',{hostId,workspacePath:workspace,clientMode:'desktop-continuous',registeredProjects:true,ports:Object.keys(handlers)},abort.signal);
      if(value?.hostId!==hostId||typeof value.leaseId!=='string'||!value.leaseId)throw Error('Invalid original Browser Host lease');
      lease={hostId,leaseId:value.leaseId};leases.set(lease.leaseId,lease);
      leaseSignals.set(lease.leaseId,new AbortController());
      if(closed||version!==generation)break;
      firstReady();
     }
     let after=0;
     while(!closed&&version===generation){
      const page=await call('poll',{...lease,after},abort.signal);
      if(!Array.isArray(page?.requests)||!Number.isSafeInteger(page.cursor)||page.cursor<after)throw Error('Invalid original Browser Host cursor');
      // A delivery is observed once. Failed reply delivery never authorizes
      // replaying a browser command with possible side effects.
      after=page.cursor;
      for(const request of page.requests){
       if(!(typeof request.id==='string'&&request.id||Number.isSafeInteger(request.id))||!request.params||typeof request.params!=='object'||Array.isArray(request.params))throw Error('Invalid original physical Host request');
       const ownedLease=lease;
       if(request.method==='host.cancel'){
        const target=inflight.get(request.params.requestId),cancelled=target?.leaseId===lease.leaseId;
        if(cancelled)target.controller.abort();
        await call('respond',{...lease,id:request.id,result:{cancelled}},abort.signal);continue;
       }
       if(!Object.hasOwn(handlers,request.method))throw Error('Unknown original physical Host request');
       if(inflight.has(request.id))continue;
       const requestController=new AbortController(),leaseController=leaseSignals.get(lease.leaseId);
       const signal=AbortSignal.any([abort.signal,leaseController.signal,requestController.signal]);
       const context={signal,workspacePath:request.projectRoot??workspace,assertCurrent(){signal.throwIfAborted();if(closed||version!==generation||leases.get(ownedLease.leaseId)!==ownedLease)throw Error('Original physical Host connection changed');}};
       const entry={controller:requestController,leaseId:ownedLease.leaseId};inflight.set(request.id,entry);
       // Continue receiving the original cancellation/control frames while an
       // original navigation, resource read or browser command awaits its owner.
       void (async()=>{
        let response;
        try{context.assertCurrent();const value=await handlers[request.method](decodeServiceWire(request.params),context);response={result:encodeServiceWire(value===undefined?null:value)};context.assertCurrent();}
        catch(error){response={error:{message:String(error?.message??error),...(typeof error?.code==='string'||typeof error?.code==='number'?{code:error.code}:{})}};}
        if(closed||version!==generation||leaseController.signal.aborted)return;
        await call('respond',{...ownedLease,id:request.id,...response},abort.signal);
       })().catch(error=>{if(!closed){onError(error);void unregister(ownedLease);}}).finally(()=>{if(inflight.get(request.id)===entry)inflight.delete(request.id);});
      }
      if(!page.requests.length)await sleep(35,abort.signal);
     }
    }catch(error){
     if(closed||version!==generation||abort.signal.aborted)break;
     if(!reported){reported=true;onError(error);}
     await unregister(lease);lease=undefined;
     await sleep(500,abort.signal);
    }
   }
  }finally{await unregister(lease);}
 }
 function restart(){
  const version=++generation;controller?.abort();
  const old=[...leases.values()];
  restarting=restarting.then(async()=>{
   await Promise.all(old.map(unregister));
   if(closed||version!==generation)return;
   const abort=new AbortController();controller=abort;
   void run(version,abort).catch(onError);
  });
  return restarting;
 }
 void restart();
 const dispose=()=>{
  if(!closed){closed=true;generation++;controller?.abort();}
  return Promise.all([...leases.values()].map(unregister));
 };
 return {ready,accountChanged:restart,dispose};
}
