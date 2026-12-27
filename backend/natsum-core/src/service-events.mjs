const eventLeaseMs=120000;

// One account owns the runtime. A lost Pocket tab owns only its connection
// and event listeners. Polls and ordinary calls renew the same lease.
export function createAttachmentScopes({now=Date.now,leaseMs=eventLeaseMs}={}){
 const rows=new Map(),closing=new Set();
 function release(key,row){
  rows.delete(key);
  const close=(async()=>{try{row.events?.dispose();}finally{await row.scope.dispose();}})();
  closing.add(close);
  close.then(()=>closing.delete(close),()=>{closing.delete(close);console.warn('Original Agent attachment cleanup failed');});
 }
 function sweep(){
  const time=now();
  for(const [key,row]of rows)if(row.mobile&&!row.pending&&time-row.touched>leaseMs)release(key,row);
 }
 const timer=setInterval(sweep,30000);timer.unref?.();
 return {
  async use(key,mobile,open,run){
   let row=rows.get(key);
   if(!row){
    if(rows.size>=512)sweep();
    if(rows.size>=512)throw Error('Too many original Agent attachments');
    row={scope:open(),mobile,pending:0,touched:now()};rows.set(key,row);
   }
   row.pending++;
   try{return await run(row);}
   finally{row.pending--;row.touched=now();}
  },
  async dispose(){
   clearInterval(timer);
   for(const [key,row]of rows)release(key,row);
   await Promise.allSettled(closing);
  },
 };
}

// The original service channel owns event semantics; this transport only
// retains acknowledged frames while a browser subscriber reconnects.
export function createServiceEvents(services,{ProxyChannel,allowed,checkPaths,now=Date.now,leaseMs=eventLeaseMs,maxBufferedBytes=64*1024*1024}){
 const subscriptions=new Map(),channels=new Map();
 const channel=name=>{
  if(!services[name])throw Error('Unknown local service');
  if(!channels.has(name))channels.set(name,ProxyChannel.fromService(services[name]));
  return channels.get(name);
 };
 const remove=id=>{const row=subscriptions.get(id);if(row){row.disposable?.dispose();subscriptions.delete(id);}};
 const sweep=()=>{for(const [id,row]of subscriptions)if(now()-row.touched>leaseMs)remove(id);};
 const timer=setInterval(sweep,30000);timer.unref?.();
 return {
  async call(method,args=[]){
   sweep();
   const value=args[0];
   if(args.length!==1||!value||typeof value!=='object'||Array.isArray(value)||typeof value.id!=='string'||!value.id||value.id.length>128)throw Error('Invalid service subscription');
   const id=value.id;
   if(method==='subscribe'){
    const target=JSON.stringify([value.service,value.event,value.arg??null]);
    const existing=subscriptions.get(id);
    if(existing){
     if(existing.target!==target)throw Error('Subscription identifier belongs to a different target');
     existing.touched=now();
     return {id,cursor:existing.acknowledged,...(existing.error?{closed:true,error:existing.error}:{})};
    }
    if(subscriptions.size>=512)throw Error('Too many active service subscriptions');
    if(typeof value.service!=='string'||typeof value.event!=='string'||!/^on[A-Z]/.test(value.event)||(!allowed[value.service]?.includes(value.event)&&!services[value.service])){process.stderr.write(`EVENTSUB-FAIL-WORKER ${value.service} ${value.event}\n`);throw Error('Unsupported service event');}
    await checkPaths(value.arg);
    const row={target,sequence:0,acknowledged:0,queue:[],bytes:0,touched:now(),disposable:null,error:null};
    // Insert first: a retained native event can fire synchronously on listen.
    subscriptions.set(id,row);
    // 中间层未声明的事件静默订阅（无 disposable），避免前端反复 400。
    if(allowed[value.service]?.includes(value.event)){
    try{row.disposable=channel(value.service).listen(null,value.event,value.arg)(data=>{
     if(row.error)return;
     const size=typeof data==='string'?Buffer.byteLength(data):data instanceof Uint8Array?data.byteLength:Buffer.byteLength(JSON.stringify(data)??'null');
     if(row.bytes+size>maxBufferedBytes){
      row.error={code:'service_event_overflow',message:'本地事件积压超出缓冲容量，请重新连接；原生任务没有被取消'};
      row.queue=[];row.bytes=0;row.disposable?.dispose();return;
     }
     row.bytes+=size;row.queue.push({sequence:++row.sequence,value:data,size});
    });}
    catch(error){remove(id);throw error;}
    }
    return {id,cursor:0};
   }
   if(method==='unsubscribe'){remove(id);return {closed:true};}
   if(method!=='poll')throw Error('Unsupported service event operation');
   const row=subscriptions.get(id);
   if(!row)return {events:[],cursor:value.after??0,closed:true};
   if(row.error)return {events:[],cursor:value.after??0,closed:true,error:row.error};
   const after=value.after??0,limit=value.limit??1000;
   if(!Number.isSafeInteger(after)||after<row.acknowledged||after>row.sequence||!Number.isSafeInteger(limit)||limit<1||limit>1000)throw Error('Invalid service event cursor');
   row.touched=now();row.acknowledged=after;
   row.queue=row.queue.filter(frame=>{if(frame.sequence<=after){row.bytes-=frame.size;return false;}return true;});
   const events=row.queue.slice(0,limit).map(({sequence,value})=>({sequence,value}));
   return {events,cursor:events.at(-1)?.sequence??after,closed:false};
  },
  dispose(){clearInterval(timer);for(const id of subscriptions.keys())remove(id);},
 };
}
