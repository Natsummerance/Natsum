// Transport composition only. The original SDK, Typert Gateway, Connection
// codecs, permissions, resource lookup and controllers keep all business logic.
import {pathToFileURL} from 'node:url';
import {createInterface} from 'node:readline';
import {PassThrough} from 'node:stream';
import {createServer} from 'node:http';
import {randomBytes,timingSafeEqual} from 'node:crypto';
import {encodeServiceWire,decodeServiceWire} from '../natsum-core/src/service-wire.mjs';
import {createWebConnectionRpc,bridgeNativeFetch} from './upstream-connection-rpc.mjs';
import {installNativeAdmission} from './native-admission.mjs';
import {dshRequire as require} from './dsh-dependencies.mjs';
// Loader imports siblings concurrently. Await ESM imports so require() cannot
// race an incompletely initialized original Connection module.
const SDK=await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-sdk-jsonrpc-server')).href);
const Remotes=await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-api-remotes')).href);
const {Peer}=await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-client-connection')).href);
const {symbols}=await import(pathToFileURL(require.resolve('@deepseek-ai/cordis')).href);
const {remoteMethods}=await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-typert-protocol')).href);
export const name='natsum-full-sdk-gateway';
export const inject=[...SDK.inject,'typertGateway','typert','connection','workspaceRegistry','sessions'];
export const Config=SDK.Config;

const record=value=>value!==null&&typeof value==='object'&&!Array.isArray(value);
const idOf=value=>{if((typeof value!=='string'&&typeof value!=='number')||String(value).length>256)throw Error('Invalid remote correlation id');return String(value);};
function uplinkBuffer(signal,maxBytes=262144){
 const queue=[];let bytes=0,waiting,ended=false,failure;
 const close=error=>{ended=true;failure=error;for(const item of queue)item.reject(error??Error('Remote uplink ended'));queue.length=0;bytes=0;waiting?.();};
 const onAbort=()=>close(signal.reason??Error('Remote stream cancelled'));
 signal.addEventListener('abort',onAbort,{once:true});
 return {
  push(value){
   if(ended)return Promise.reject(failure??Error('Remote uplink ended'));
   const size=Buffer.byteLength(JSON.stringify(encodeServiceWire(value)));
   if(bytes+size>maxBytes){const error=Object.assign(Error('Remote uplink buffer exceeded'),{code:'gateway/uplink-overflow'});close(error);return Promise.reject(error);}
   return new Promise((resolve,reject)=>{queue.push({value,size,resolve,reject});bytes+=size;waiting?.();});
  },
  end(){ended=true;waiting?.();},
  close,
  dispose(){signal.removeEventListener('abort',onAbort);close(Error('Remote stream closed'));},
  async *[Symbol.asyncIterator](){
   for(;;){
    if(queue.length){const item=queue.shift();bytes-=item.size;item.resolve();yield item.value;continue;}
    if(failure)throw failure;
    if(ended)return;
    await new Promise(resolve=>{waiting=resolve;});waiting=undefined;
   }
  },
 };
}

export function createRemoteCarrier(ctx,peer,output=process.stdout){
 const streams=new Map(),requests=new Map();let disposed=false;
 const nativeAdmission=installNativeAdmission(ctx);
 const send=value=>new Promise((resolve,reject)=>{if(output.destroyed)return reject(Error('Native parent transport closed'));output.write(JSON.stringify(encodeServiceWire(value))+'\n',error=>error?reject(error):resolve());});
 // SDK 的 subagent.started 是持久会话的创建事件。续跑时 ID 不变，
 // 用原生生命周期的 runId 区分每次执行，在 Gateway 再次校验后才允许中止。
 const activations=new Map();
 const offStart=ctx.on('subagent/start',info=>{
  if(!info.local)return;
  const {id,runId,parentSessionId}=info;
  activations.set(id,runId);
  return send({jsonrpc:'2.0',method:'natsum/subagent/start',params:{childSessionId:id,runId,parentSessionId}});
 });
 const offEnd=ctx.on('subagent/end',info=>{
  if(activations.get(info.id)===info.runId)activations.delete(info.id);
 });
 const notify=(id,kind,fields={})=>send({jsonrpc:'2.0',method:'natsum/remote/stream',params:{id,kind,...fields}});
 const originalFetch=ctx.connection.createSharedFetchHandler('/api');
 const rawToken=randomBytes(32).toString('hex');
 const rawServer=createServer((request,response)=>{
  const expected='127.0.0.1:'+rawServer.address().port;
  const supplied=Buffer.from(String(request.headers.authorization??'').replace(/^Bearer /,''));
  if(request.headers.host!==expected||request.headers.origin||request.headers['sec-fetch-site']||supplied.length!==rawToken.length||!timingSafeEqual(supplied,Buffer.from(rawToken))){response.writeHead(403).end();return;}
  // Reuse the exact original streaming/buffered route selection, disconnect
  // cancellation, multipart framing and backpressure. No base64 upload copy.
  void bridgeNativeFetch(request,response,originalFetch,peer).catch(()=>{
   if(!response.headersSent)response.writeHead(502);response.end();
  });
 });
 const rawReady=new Promise((resolve,reject)=>{rawServer.once('error',reject);rawServer.listen(0,'127.0.0.1',resolve);});
 void rawReady.catch(()=>{});
 const fetchOriginal=(route,init,signal)=>{
  const relative=typeof route==='string'?route.replace(/^\//,''):'';
  const url=new URL(relative,'http://natsum-native.invalid/');
  if(!relative.startsWith('api/')||url.origin!=='http://natsum-native.invalid'||!url.pathname.startsWith('/api/')||url.hash)throw Error('Invalid native Remote route');
  return originalFetch.fetch(new Request(url,{...init,signal}),peer);
 };
 const unary=createWebConnectionRpc((route,init)=>fetchOriginal(String(route),init,init.signal));
 const descriptor=d=>({id:d.id,service:d.service,namespace:d.namespace,method:d.method,...(d.mode?{mode:d.mode}:{}),invocation:d.invocation,scope:d.scope,
  parameters:d.parameters.map(p=>({name:p.name,wire:p.wire,source:p.source,lookup:p.lookup,acceptsUndefined:p.acceptsUndefined,codec:{mode:p.codec.mode,typeSymbol:p.codec.typeSymbol}})),
  cancellation:d.cancellation,...(d.uplink?{uplink:{codec:{mode:d.uplink.codec.mode,typeSymbol:d.uplink.codec.typeSymbol}}}:{}),result:{mode:d.result.mode,typeSymbol:d.result.typeSymbol},description:d.description});
 async function run(message){
  const method=message.method.slice('natsum/remote/'.length),params=decodeServiceWire(message.params??{}),key=idOf(params.requestId??message.id);
  if(disposed)throw Error('Native Remote carrier closed');
  const reply=result=>send({jsonrpc:'2.0',id:message.id,result:result??null});
  if(method==='bind'){
   const session=ctx.sessions.get(params.sessionId);
   if(!session)throw Error('Native session is not live');
   const workspace=await ctx.workspaceRegistry.create(session.header.cwd);
   await workspace.attachSession(session.id);
   await reply(nativeAdmission.bind(params));return;
  }
  // Private owner query. NativeServices does not publish this method or secret
  // through the browser-facing generic nativeRemote contract.
  if(method==='endpoint'){await rawReady;await reply({url:'http://127.0.0.1:'+rawServer.address().port,token:rawToken});return;}
  if(method==='subagent/stop'){
   if(!params.executionId||activations.get(params.taskId)!==params.executionId)throw Error('子任务已结束或执行标识已失效');
   const result=await unary.call('/api','subagents/interruptByUser',{args:{childSessionId:params.taskId}});
   if(!result?.ok||!result.value?.accepted)throw Error(result?.error?.message??'DSH 未确认子任务中止');
   await reply(result.value);return;
  }
  if(method==='describe'){
   const rows=new Map();for(const d of [...ctx.typert.remotes.list(),...ctx.typert.local.list()])rows.set(d.namespace+'/'+d.method,descriptor(d));
   // Strict reflection is only part of the original gateway. SRC controllers
   // register Remote markers; use its pinned resolver to obtain their exact
   // original names, lookup/context arguments and stream signatures as well.
   const unavailable=[];
   for(const [service,definition] of Object.entries(ctx.reflect.props)){
    if(definition.type!=='service')continue;
    const receiver=ctx.get(service);if(!receiver||typeof receiver!=='object')continue;
    const original=receiver[symbols.original]??receiver,namespace=original.typertRemote?.namespace;
    if(typeof namespace!=='string')continue;
    for(const marker of remoteMethods(original)){
     const member=marker.exportName??marker.method,endpoint=namespace+'/'+member;
     try{rows.set(endpoint,descriptor(ctx.typertGateway.resolveDescriptor(namespace,member,endpoint)));}
     catch(error){unavailable.push({endpoint,error:ctx.typertGateway.wireStream.failure(error)});}
    }
   }
   await reply({methods:[...rows.values()],unavailable,dynamicSrcDispatch:true});return;
  }
  if(method==='cancel'){requests.get(idOf(params.id))?.abort(Error('Remote request cancelled'));await reply({cancelled:true});return;}
  if(method==='stream/push'){const row=streams.get(idOf(params.id));if(!row)throw Error('Remote stream not found');await row.uplink.push(params.value);await reply({accepted:true});return;}
  if(method==='stream/end'){const row=streams.get(idOf(params.id));if(!row)throw Error('Remote stream not found');row.uplink.end();await reply({ended:true});return;}
  if(method==='stream/cancel'){const row=streams.get(idOf(params.id));row?.controller.abort(Error('Remote stream cancelled'));await reply({closed:true});return;}
  if(method==='stream/open'){
   const id=idOf(params.id),existing=streams.get(id),signature=JSON.stringify([params.endpoint,params.payload]);
   if(existing){if(existing.signature!==signature)throw Error('Remote stream id belongs to another endpoint');await reply({id});return;}
   const controller=new AbortController(),uplink=uplinkBuffer(controller.signal),row={controller,uplink,signature};streams.set(id,row);
   try{
    const iterator=await ctx.typertGateway.wireStream.open(params.endpoint,params.payload,uplink,peer,controller.signal);
    // Listener registration and the original opening handshake finish before
    // ACK; stdout ordering guarantees ACK precedes the first data notification.
    await reply({id});
    void (async()=>{
     try{for await(const value of iterator)await notify(id,'data',{value});await notify(id,'end');}
     catch(error){await notify(id,'error',{error:ctx.typertGateway.wireStream.failure(error)}).catch(()=>{});}
     finally{uplink.dispose();streams.delete(id);}
    })();
   }catch(error){controller.abort(error);uplink.dispose();streams.delete(id);throw error;}
   return;
  }
  if(!['invoke','fetch'].includes(method))throw Error('Unknown native Remote transport method');
  if(requests.has(key))throw Error('Remote request id already active');
  const controller=new AbortController();requests.set(key,controller);
  try{
   if(method==='invoke'){
    const result=await unary.call('/api',params.namespace+'/'+params.method,{args:params.args??{}},controller.signal);
    await reply(result);
   }else{
    const response=await fetchOriginal(params.route,{method:params.method??'POST',headers:params.headers,body:params.body},controller.signal);
    await reply({status:response.status,headers:[...response.headers],body:new Uint8Array(await response.arrayBuffer())});
   }
  }finally{requests.delete(key);}
 }
 return {
  accept(message){
   if(!record(message)||typeof message.method!=='string'||!message.method.startsWith('natsum/remote/'))return false;
   void run(message).catch(error=>send({jsonrpc:'2.0',id:message.id??null,error:{code:-32603,message:error.message,data:ctx.typertGateway.wireStream.failure(error)}}).catch(()=>{}));return true;
  },
  dispose(){if(disposed)return;disposed=true;offStart();offEnd();activations.clear();nativeAdmission.dispose();for(const controller of requests.values())controller.abort(Error('Native parent disconnected'));for(const row of streams.values())row.controller.abort(Error('Native parent disconnected'));requests.clear();streams.clear();rawServer.close();rawServer.closeAllConnections();},
 };
}

export function apply(ctx,config){
 const input=new PassThrough(),output=config.output??process.stdout;
 SDK.apply(ctx,{...config,input,output});
 // SDK 会话先向 Natsum 转交问答和授权，其他会话继续走原版 Gateway。
 // 独立 Loader 行并发挂载会让没有 Web 监听者的 waterfall 先拿到请求，永不返回。
 ctx.effect(()=>{
  const peer=new Peer(ctx,{principal:{kind:'owner'},interactions:'answer'});
  const carrier=createRemoteCarrier(ctx,peer,output);
  const lines=createInterface({input:config.input??process.stdin,crlfDelay:Infinity});
  lines.on('line',line=>{let message;try{message=JSON.parse(line);}catch{input.write(line+'\n');return;}if(!carrier.accept(message))input.write(line+'\n');});
  lines.on('close',()=>input.end());
  return async()=>{carrier.dispose();lines.close();input.end();await peer.dispose();};
 },'natsum.full-remote-carrier');
 Remotes.apply(ctx);
}
