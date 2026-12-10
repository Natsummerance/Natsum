import {ProxyChannel, type IChannel, type CancellationToken, type Event} from "@gloom/rpc";
import {requestLocal} from "./natsum-chat.js";

export function encodeServiceValue(value:unknown):unknown {
  if(value instanceof Uint8Array){
    let data="";
    for(let offset=0;offset<value.length;offset+=32768)data+=String.fromCharCode(...value.subarray(offset,offset+32768));
    return {__natsumBytes:btoa(data)};
  }
  if(Array.isArray(value))return value.map(encodeServiceValue);
  if(value&&typeof value==="object")return Object.fromEntries(Object.entries(value).map(([key,item])=>[key,encodeServiceValue(item)]));
  return value;
}
export function decodeServiceValue(value:unknown):unknown {
  if(Array.isArray(value))return value.map(decodeServiceValue);
  if(value&&typeof value==="object"){
    if("__natsumBytes" in value&&typeof value.__natsumBytes==="string"&&Object.keys(value).length===1)
      return Uint8Array.from(atob(value.__natsumBytes),char=>char.charCodeAt(0));
    return Object.fromEntries(Object.entries(value).map(([key,item])=>[key,decodeServiceValue(item)]));
  }
  return value;
}

type EventPage={events:{sequence:number;value:unknown}[];cursor:number;closed:boolean;error?:{code?:string;message?:string}};
export interface NatsumServiceBridge {
  service<T extends object>(name:string):T;
  dispose():void;
}
export function createNatsumServiceBridge(options:{
  afterCall?:(service:string,method:string,args:unknown[],result:unknown)=>void|Promise<void>;
  onError?:(error:Error)=>void;
  executor?:()=>string;
  workspacePath?:()=>string;
  request?:typeof requestLocal;
}={}):NatsumServiceBridge {
  const attachmentId=crypto.randomUUID();
  let closed=false;
  const subscriptions=new Set<()=>void>();
  const services=new Map<string,object>();
  const call=async<T>(service:string,method:string,args:unknown[],signal?:AbortSignal):Promise<T>=>{
    // 终端属于主 Host；未显式给 cwd 的原调用仍应使用当前窗口的工作区。
    if(service==="terminal"&&method==="create"&&options.workspacePath){
      const create=args[0]&&typeof args[0]==="object"?args[0] as Record<string,unknown>:{};
      if(typeof create.cwd!=="string"||!create.cwd)args=[{...create,cwd:options.workspacePath()},...args.slice(1)];
    }
    const eventOwner=service==="events"&&args[0]&&typeof args[0]==="object"&&"service" in args[0]?args[0].service:undefined;
    const response=await (options.request??requestLocal)("gloom",{service,method,args:encodeServiceValue(args),attachmentId,
      ...((["agent","session","tasks","nativeRemote","pluginManagement","managedWorktree"].includes(service)||typeof eventOwner==="string"&&["agent","session","tasks","nativeRemote","pluginManagement","managedWorktree"].includes(eventOwner))&&options.executor?{executor:options.executor()}:{}),
    },signal??AbortSignal.timeout(15000));
    const body=await response.json();
    if(!response.ok||!("value" in body))throw Object.assign(new Error(body?.error?.message??"本机服务调用失败"),{status:response.status,...(body?.error?.code?{code:body.error.code}:{})});
    return decodeServiceValue(body.value) as T;
  };
  return {
    service<T extends object>(name:string):T {
      if(services.has(name))return services.get(name) as T;
      const registrations=new Set<Promise<void>>();
      const channel:IChannel={
        async call<R>(method:string,args?:unknown[],token?:CancellationToken):Promise<R>{
          if(closed)throw new Error("服务连接已关闭");
          // 原 IChannel 先登记 listen 包，再处理后续 RPC；HTTP 并行不能反转这条顺序。
          await Promise.all(registrations);
          if(closed)throw new Error("服务连接已关闭");
          const controller=new AbortController();
          const cancel=token?.onCancellationRequested(()=>controller.abort());
          if(token?.isCancellationRequested)controller.abort();
          try{
            // 原 RPC 的业务调用允许长 Git/模型操作完成；只由调用方明确取消。
            const result=await call<R>(name,method,args??[],controller.signal);
            await options.afterCall?.(name,method,args??[],result);
            return result;
          }finally{cancel?.dispose();}
        },
        listen<R>(event:string,arg?:unknown):Event<R>{
          return (listener)=>{
            const id=crypto.randomUUID();
            let acknowledge=()=>{};
            const ready=new Promise<void>(resolve=>{acknowledge=resolve;});
            registrations.add(ready);
            const finishRegistration=()=>{registrations.delete(ready);acknowledge();};
            let disposed=false,registered=false,timer:ReturnType<typeof setTimeout>|undefined;
            let after=0,delay=100,reported=false;
            const release=()=>{
              if(disposed)return;
              disposed=true;
              finishRegistration();
              if(timer)clearTimeout(timer);
              subscriptions.delete(release);
              if(registered)void call("events","unsubscribe",[{id,service:name}]).catch(()=>{});
            };
            const poll=async()=>{
              if(disposed||closed)return;
              try{
                if(!registered){
                  const reply=await call<{id:string;cursor:number}>("events","subscribe",[{id,service:name,event,arg}]);
                  if(reply.id!==id)throw new Error("服务事件订阅标识无效");
                  registered=true;
                  finishRegistration();
                  if(disposed||closed){void call("events","unsubscribe",[{id,service:name}]).catch(()=>{});return;}
                }
                const page=await call<EventPage>("events","poll",[{id,service:name,after,limit:1000}]);
                if(disposed||closed)return;
                if(page.error){
                  options.onError?.(Object.assign(new Error(page.error.message??"服务事件订阅已中断，请重新连接"),page.error.code?{code:page.error.code}:{}));
                  release();
                  return;
                }
                if(!Array.isArray(page.events))throw new Error("服务事件响应无效");
                for(const frame of page.events){
                  if(!Number.isSafeInteger(frame.sequence)||frame.sequence<=after)continue;
                  after=frame.sequence;
                  try{listener(frame.value as R);}catch(error){options.onError?.(error instanceof Error?error:new Error(String(error)));}
                }
                reported=false;
                if(page.closed){release();return;}
                delay=page.events.length?100:Math.min(500,delay+100);
              }catch(error){
                if(disposed||closed)return;
                const status=error&&typeof error==="object"&&"status" in error?Number(error.status):0;
                // 未装配 owner/事件的永久错误不是断网；继续重试会把后续同服务 RPC 永远卡在订阅 ACK。
                if(status>=400&&status<500||status===501){
                  options.onError?.(error instanceof Error?error:new Error(String(error)));release();return;
                }
                if(!reported){options.onError?.(error instanceof Error?error:new Error(String(error)));reported=true;}
                delay=Math.min(5000,Math.max(500,delay*2));
              }
              if(!disposed&&!closed)timer=setTimeout(()=>void poll(),delay);
            };
            subscriptions.add(release);
            const disposable={dispose:release};
            void poll();
            return disposable;
          };
        },
      };
      const service=ProxyChannel.toService<T>(channel);
      services.set(name,service);
      return service;
    },
    dispose(){
      if(closed)return;
      closed=true;
      for(const release of subscriptions)release();
      services.clear();
    },
  };
}
