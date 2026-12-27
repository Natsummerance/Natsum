// Keep the original Connection caller: it owns rpcId validation and binary attachments.
import {createWebConnectionRpc} from "../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-client-connection/src/client/rpc.ts";

type Fields=Record<string,unknown>;
type Frame={id:string;kind:"data"|"end"|"error";value?:unknown;error?:{code?:string;message?:string}};
type Control=(method:string,params:Fields,signal?:AbortSignal,sessionId?:string)=>Promise<unknown>;
type Subscribe=(listener:(frame:Frame)=>void)=>()=>void;
const record=(value:unknown):value is Fields=>!!value&&typeof value==="object"&&!Array.isArray(value);
const nativeError=(value:unknown)=>Object.assign(new Error(record(value)&&typeof value.message==="string"?value.message:"DSH 原生远程操作失败"),record(value)?{...(typeof value.code==="string"?{code:value.code}:{}),...(value.details!==undefined?{details:value.details}:{})}:{});
function bytes(value:unknown):Uint8Array {
  if(value instanceof Uint8Array)return value;
  if(record(value)&&typeof value.__natsumBytes==="string")return Uint8Array.from(atob(value.__natsumBytes),char=>char.charCodeAt(0));
  throw new TypeError("DSH 原生响应缺少原始字节");
}

export function createNativeDumpsTransport(control:Control,subscribe:Subscribe,options:{sessionId?:()=>string;fetch?:(input:string|URL,init:RequestInit)=>Promise<Response>}={}){
  const streams=new Map<string,{cancel:()=>void}>();
  let disposed=false;
  const nativeFetch=async(input:string|URL,init:RequestInit={})=>{
    if(disposed)throw new Error("DSH 远程连接已关闭");
    const sessionId=options.sessionId?.();
    const route=String(input);
    // 原 Connection 只产生 document-relative api 路径；不能让载体变成任意 URL 代理。
    const target=new URL(route,"http://natsum-native.invalid/");
    if(!route.startsWith("api/")||target.origin!=="http://natsum-native.invalid"||!target.pathname.startsWith("/api/")||target.hash)throw new TypeError("DSH 原生接口路径无效");
    const body=init.body==null?undefined:typeof init.body==="string"?init.body:new Uint8Array(await new Response(init.body).arrayBuffer());
    let request:unknown;
    if(typeof body==="string")try{request=JSON.parse(body);}catch{/* 原 Connection 自定义 route 可接受普通文本或二进制。 */}
    const requestId=record(request)&&typeof request.rpcId==="string"?request.rpcId:crypto.randomUUID();
    const abort=()=>{void control("cancel",{id:requestId},undefined,sessionId).catch(()=>{});};
    init.signal?.throwIfAborted();
    init.signal?.addEventListener("abort",abort,{once:true});
    try{
      const value=await control("fetch",{route,method:init.method??"GET",headers:Array.from(new Headers(init.headers)),body,requestId},init.signal??undefined,sessionId);
      if(!record(value)||typeof value.status!=="number"||!Array.isArray(value.headers))throw new TypeError("DSH 原生 HTTP 响应无效");
      const data=bytes(value.body);
      // 拷贝为当前 realm 的 ArrayBuffer，保留 multipart boundary 与全部附件。
      return new Response(new Uint8Array(data).buffer,{status:value.status,headers:value.headers as [string,string][]});
    }finally{init.signal?.removeEventListener("abort",abort);}
  };
  const rpc=createWebConnectionRpc(options.fetch??nativeFetch,async function*(endpoint,payload,signal,uplink){
    if(disposed)throw new Error("DSH 远程连接已关闭");
    const sessionId=options.sessionId?.();
    const command=(method:string,params:Fields,signal?:AbortSignal)=>control(method,params,signal,sessionId);
    signal.throwIfAborted();
    const id=crypto.randomUUID(),queue:Frame[]=[];
    let wake:()=>void=()=>{},ended=false,failure:Error|undefined,buffered=0;
    let uplinkTask:Promise<void>|undefined;
    const iterator=uplink?.[Symbol.asyncIterator]();
    let opened=false,released=false;
    const cancel=()=>{
      ended=true;wake();
      if(!opened||released)return;
      released=true;
      void command("stream/cancel",{id}).catch(()=>{});
    };
    const unsubscribe=subscribe(frame=>{
      if(frame.id!==id||ended)return;
      if(frame.kind==="data"){
        // 不静默丢帧；慢消费者超过本地容量时明确失败，并只释放这个订阅。
        const size=new TextEncoder().encode(JSON.stringify(frame.value)??"").byteLength;
        if(buffered+size>64*1024*1024){failure=nativeError({code:"native_remote_overflow",message:"DSH 流缓冲超出容量，请重新连接；原生任务没有被取消"});cancel();return;}
        buffered+=size;queue.push(frame);
      }else{released=true;ended=true;if(frame.kind==="error")failure=nativeError(frame.error);}
      wake();
    });
    streams.set(id,{cancel});signal.addEventListener("abort",cancel,{once:true});
    try{
      // Host 的同服务 ACK 屏障保证事件监听先于 open，首帧不会落在监听之外。
      // 保留开流回执。用户在等待回执时退出，只在宿主确实接管后释放一次。
      await command("stream/open",{id,endpoint,payload});
      opened=true;
      if(ended&&!released)cancel();
      signal.throwIfAborted();
      if(iterator)uplinkTask=(async()=>{
        try{
          while(!ended&&!signal.aborted){
            const item=await iterator.next();
            if(item.done)break;
            if(ended||signal.aborted)return;
            await command("stream/push",{id,value:item.value},signal);
          }
          if(!ended&&!signal.aborted)await command("stream/end",{id},signal);
        }catch(error){if(!ended&&!signal.aborted){failure=error instanceof Error?error:new Error(String(error));cancel();}}
      })();
      while(true){
        signal.throwIfAborted();
        while(queue.length){
          const frame=queue.shift()!;
          buffered-=new TextEncoder().encode(JSON.stringify(frame.value)??"").byteLength;
          yield frame.value;
          signal.throwIfAborted();
        }
        if(ended){if(failure)throw failure;break;}
        await new Promise<void>(resolve=>{wake=resolve;});
      }
    }finally{
      unsubscribe();streams.delete(id);signal.removeEventListener("abort",cancel);cancel();
      // 不等待可能仍在阻塞的用户 uplink.next()；原 signal 已释放该流。
      if(iterator?.return)void Promise.resolve(iterator.return()).catch(()=>{});void uplinkTask;
    }
  });
  return {rpc,fetch:nativeFetch,dispose(){disposed=true;for(const stream of streams.values())stream.cancel();streams.clear();}};
}
