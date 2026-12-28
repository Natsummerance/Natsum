import {ProxyChannel, type IChannel, type CancellationToken, type Event} from "@gloom/rpc";
import {pocketQuery,serviceError} from "./natsum-workspace.js";
import {requestLocal} from "./natsum-chat.js";

export function encodeServiceValue(value:unknown):unknown {
  if(value instanceof ArrayBuffer)return encodeServiceValue(new Uint8Array(value));
  if(value instanceof Uint8Array){
    let data="";
    for(let offset=0;offset<value.length;offset+=32768)data+=String.fromCharCode(...value.subarray(offset,offset+32768));
    return {__natsumBytes:btoa(data)};
  }
  if(Array.isArray(value))return value.map(encodeServiceValue);
  if(value && typeof value==="object" && "toJSON" in value && typeof value.toJSON==="function")
    return encodeServiceValue(value.toJSON());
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
  watchExecutor?:(listener:()=>void)=>()=>void;
  workspacePath?:()=>string;
  batchEvents?:boolean|"desktop-continuous"|"web-remote-replayable";
  request?:typeof requestLocal;
}={}):NatsumServiceBridge {
  const attachmentId=crypto.randomUUID();
  const desktop=options.batchEvents==="desktop-continuous";
  // 冷启动期间渲染线程可能还在加载原生面板。只延长桌面事件登记和等待其 ACK 的时限。
  const registrationTimeout=desktop?45000:15000;
  const reportedBatches=new WeakSet<object>();
  let closed=false;
  const subscriptions=new Set<()=>void>();
  const services=new Map<string,object>();
  const scoped=new Set(["agent","session","tasks","nativeRemote","pluginManagement","managedWorktree","offPeakTask"]);
  const call=async<T>(service:string,method:string,args:unknown[],signal?:AbortSignal,executor=options.executor?.()):Promise<T>=>{
    // 终端属于主 Host；未显式给 cwd 的原调用仍应使用当前窗口的工作区。
    if(service==="terminal"&&method==="create"&&options.workspacePath){
      const create=args[0]&&typeof args[0]==="object"?args[0] as Record<string,unknown>:{};
      if(typeof create.cwd!=="string"||!create.cwd)args=[{...create,cwd:options.workspacePath()},...args.slice(1)];
    }
    const eventOwner=service==="events"&&args[0]&&typeof args[0]==="object"&&"service" in args[0]?args[0].service:undefined;
    const payload={service,method,args:encodeServiceValue(args),attachmentId,
      ...(executor&&scoped.has(typeof eventOwner==="string"?eventOwner:service)?{executor}:{})};
    return pocketQuery(service,method,signal,async()=>{
      if(closed && service!=="events")throw new DOMException("服务连接已关闭","AbortError");
      const registering=service==="events"&&(method==="subscribe"||method==="subscribeBatch");
      const response=await (options.request??requestLocal)("gloom",payload,signal??AbortSignal.timeout(registering?registrationTimeout:15000));
      const body=await response.json();
      if(!response.ok||!body||!("value" in body))throw serviceError(response.status,body?.error);
      return decodeServiceValue(body.value) as T;
    });
  };
  type Pending<T>={input:object;resolve:(value:T)=>void;reject:(error:unknown)=>void};
  type Poll=Pending<EventPage>&{signal:AbortSignal};
  type Reply<T>={value:T}|{status:number;error:{code?:string;message?:string}};
  type Control="subscribe"|"unsubscribe";
  async function submitBatch<T>(method:Control|"poll",route:string|undefined,rows:Pending<T>[],signal?:AbortSignal){
    try{
      if(method!=="poll" && rows.length===1){
        rows[0]!.resolve(await call<T>("events",method,[rows[0]!.input],undefined,route));
        return;
      }
      const replies=await call<Reply<T>[]>("events",method+"Batch",rows.map(row=>row.input),signal,route);
      if(!Array.isArray(replies)||replies.length!==rows.length)throw new Error("事件回执数量不一致");
      rows.forEach((row,i)=>{
        const reply=replies[i];
        if(!reply || typeof reply!=="object")row.reject(new Error("缺少事件回执"));
        else if("error" in reply)row.reject(serviceError(reply.status,reply.error));
        else if("value" in reply)row.resolve(reply.value);
        else row.reject(new Error("无效的事件回执"));
      });
    }catch(error){rows.forEach(row=>row.reject(error));}
  }
  // 每个桥只属于一个 attachment。首屏同步登记大量事件，逐条 HTTP 会挤占发消息的连接。
  // 按原执行器及方向在微任务末尾发送，不延长轮询时间。关闭后仍需发出退订和迟到 ACK 的释放。
  const controls=new Map<string,Pending<unknown>[]>();
  function enqueueControl(method:Control,name:string,route:string|undefined,input:object){
    const routed=scoped.has(name), executor=routed ? route??"" : "";
    const key=JSON.stringify([method,routed,executor]);
    return new Promise<unknown>((resolve,reject)=>{
      const item={input,resolve,reject};
      const active=controls.get(key);
      if(active && active.length<32){active.push(item);return;}
      const group=[item];
      controls.set(key,group);
      queueMicrotask(()=>{
        if(controls.get(key)===group)controls.delete(key);
        void submitBatch(method,executor,group);
      });
    });
  }
  async function pollShared(route:string|undefined,rows:Poll[]){
    // 切核和关页会释放旧监听。仍有一个监听要读这一批时，不能取消共享请求。
    const controller=new AbortController();
    const stop=()=>{if(rows.every(row=>row.signal.aborted))controller.abort();};
    for(const row of rows)row.signal.addEventListener("abort",stop,{once:true});
    try{
      await submitBatch("poll",route,rows,AbortSignal.any([controller.signal,AbortSignal.timeout(15000)]));
    }finally{
      for(const row of rows)row.signal.removeEventListener("abort",stop);
    }
  }
  const queues=new Map<string|undefined,Poll[]>();
  function batchPoll(route:string|undefined,input:object,signal:AbortSignal){
    return new Promise<EventPage>((resolve,reject)=>{
      const item={input,signal,resolve,reject};
      const active=queues.get(route);
      const remote=options.batchEvents==="web-remote-replayable";
      if(active&&(remote||active.length<32)){active.push(item);return;}
      const group=[item];
      queues.set(route,group);
      setTimeout(async()=>{
        // 远控端的同一路由只留一批在途轮询。等待期间新订阅继续入队，
        // 逐批保留各自游标和撤销信号，给权限、问答和发送留出连接。
        if(!remote&&queues.get(route)===group)queues.delete(route);
        try{
          while(group.length){
            const rows=group.splice(0,32).filter(row=>{
              if(!closed&&!row.signal.aborted)return true;
              row.reject(new DOMException("取消轮询","AbortError"));
              return false;
            });
            if(!rows.length)continue;
            if(remote||desktop)await pollShared(route,rows);
            else await submitBatch("poll",route,rows);
          }
        }finally{
          if(queues.get(route)===group)queues.delete(route);
        }
      },32);
    });
  }
  return {
    service<T extends object>(name:string):T {
      if(services.has(name))return services.get(name) as T;
      const registrations=new Set<Promise<void>>();
      const report=(error:unknown)=>options.onError?.(error instanceof Error?error:new Error(String(error)));
      const channel:IChannel={
        async call<R>(method:string,args?:unknown[],token?:CancellationToken):Promise<R>{
          if(closed)throw new Error("服务连接已关闭");
          // 原 IChannel 先登记 listen 包，再处理后续 RPC；HTTP 并行不能反转这条顺序。
          const executor=options.executor?.();
          while(registrations.size){
            let timeout:ReturnType<typeof setTimeout>|undefined;
            try{
              await Promise.race([Promise.all(registrations), new Promise<never>((_,reject)=>{
                timeout=setTimeout(()=>reject(new Error("服务事件连接超时，请重试")),registrationTimeout);
              })]);
            }finally{if(timeout)clearTimeout(timeout);}
          }
          if(closed)throw new Error("服务连接已关闭");
          const controller=new AbortController();
          const cancel=token?.onCancellationRequested(()=>controller.abort());
          if(token?.isCancellationRequested)controller.abort();
          try{
            // 原 RPC 的业务调用允许长 Git/模型操作完成；只由调用方明确取消。
            if(controller.signal.aborted)throw controller.signal.reason;
            const result=await call<R>(name,method,args??[],controller.signal,executor);
            // 写入已有服务端回执。列表刷新失败单独上报，不能让调用方重复提交。
            try{if(!closed)await options.afterCall?.(name,method,args??[],result);}
            catch(error){report(error);}
            return result;
          }finally{cancel?.dispose();}
        },
        listen<R>(event:string,arg?:unknown):Event<R>{
          return (listener)=>{
            if(closed)throw new Error("服务连接已关闭");
            let executor=options.executor?.(), disposed=false, stop=()=>{};
            const subscribe=()=>{
              const id=crypto.randomUUID(), route=executor;
              const send=<T,>(method:Control|"poll",params:object,signal?:AbortSignal)=>{
                const input={id,service:name,...params};
                if((desktop||options.batchEvents==="web-remote-replayable") && method!=="poll")
                  return enqueueControl(method,name,route,input) as Promise<T>;
                return call<T>("events",method,[input],signal,route);
              };
              let acknowledge=()=>{};
              const ready=new Promise<void>(resolve=>{acknowledge=resolve;});
              registrations.add(ready);
              const finish=()=>{registrations.delete(ready);acknowledge();};
              let dead=false,registered=false,timer:ReturnType<typeof setTimeout>|undefined;
              let after=0,delay=100,reported=false;
              const controller=new AbortController();
              const unsubscribe=()=>{void send("unsubscribe",{}).catch(()=>{});};
              stop=()=>{
                if(dead)return;
                dead=true;
                finish();
                if(timer)clearTimeout(timer);
                controller.abort();
                if(registered)unsubscribe();
              };
              const poll=async()=>{
                if(dead||closed)return;
                try{
                  if(!registered){
                    const reply=await send<{id:string;cursor:number}>("subscribe",{event,arg});
                    if(reply.id!==id)throw new Error("服务事件订阅标识无效");
                    registered=true;
                    finish();
                    if(dead||closed){unsubscribe();return;}
                    after=reply.cursor??0;
                  }
                  const page=options.batchEvents
                    ? await batchPoll(scoped.has(name)?route:undefined,{id,service:name,after,limit:1000},controller.signal)
                    : await send<EventPage>("poll",{after,limit:1000},
                      AbortSignal.any([controller.signal,AbortSignal.timeout(15000)]));
                  if(dead||closed)return;
                  if(page.error){
                    report(serviceError(409,page.error));
                    stop();
                    return;
                  }
                  if(!Array.isArray(page.events))throw new Error("服务事件响应无效");
                  for(const frame of page.events){
                    if(dead||closed)return;
                    if(!Number.isSafeInteger(frame.sequence)||frame.sequence<=after)continue;
                    after=frame.sequence;
                    try{listener(frame.value as R);}catch(error){report(error);}
                  }
                  if(dead||closed)return;
                  reported=false;
                  // 休眠或 Host 重启后旧订阅可能已过期，等待新 ACK 并从新游标恢复。
                  if(page.closed){registered=false;timer=setTimeout(subscribe,500);return;}
                  delay=page.events.length?100:Math.min(500,delay+100);
                }catch(error){
                  if(dead||closed)return;
                  const status=error&&typeof error==="object"&&"status" in error?Number(error.status):0;
                  // 同一设备重新登记会拒绝旧连接的迟到响应。只续接原订阅与游标，
                  // 其他冲突或失权仍终止；普通 RPC（含写操作）不进入这个重试循环。
                  const renewed=options.batchEvents==="web-remote-replayable" && status===409 &&
                    !!error && typeof error==="object" && "code" in error && error.code==="device_reconnected";
                  if((status>=400&&status<500&&status!==429&&status!==408&&!renewed)||status===501){
                    report(error);stop();return;
                  }
                  if(!reported&&!renewed){
                    // 同一批传输失败时，所有观察者收到的是同一个异常。每项鉴权失败仍独立上报。
                    const shared=desktop&&!status&&error&&typeof error==="object"?error:undefined;
                    if(!shared||!reportedBatches.has(shared))report(error);
                    if(shared)reportedBatches.add(shared);
                    reported=true;
                  }
                  delay=Math.min(5000,Math.max(500,delay*2));
                }
                if(!dead&&!closed)timer=setTimeout(()=>void poll(),delay);
              };
              void poll();
            };
            const unwatch=scoped.has(name)?options.watchExecutor?.(()=>{
              const next=options.executor?.();
              if(disposed||closed||next===executor)return;
              stop();executor=next;subscribe();
            }):undefined;
            const release=()=>{
              if(disposed)return;
              disposed=true;
              unwatch?.();stop();subscriptions.delete(release);
            };
            subscriptions.add(release);
            subscribe();
            const disposable={dispose:release};
            return disposable;
          };
        },
      };
      if(name==="terminal"){
        // 原 RPC 对同一 PTY 保序。多个 HTTP 连接并行写入会交换字符，甚至让回车先于命令到达。
        const tails=new Map<string,Promise<unknown>>();
        const dispatch=channel.call.bind(channel);
        channel.call=<R,>(method:string,args?:unknown[],token?:CancellationToken):Promise<R>=>{
          const id=(args?.[0] as {id?:unknown}|undefined)?.id;
          if(typeof id!=="string"||!["write","resize","dispose"].includes(method))
            return dispatch<R>(method,args,token);
          const previous=tails.get(id);
          const send=()=>dispatch<R>(method,args,token);
          const next=previous?previous.then(send):send();
          tails.set(id,next);
          const clear=()=>{if(tails.get(id)===next)tails.delete(id);};
          void next.then(clear,error=>{if(tails.get(id)===next)report(error);clear();});
          return next;
        };
      }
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
