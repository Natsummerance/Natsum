import type {Event} from "@gloom/rpc";
import {createNatsumServiceBridge} from "./natsum-service-channel.js";
import {natsumCredentials,natsumPath} from "./natsum-chat.js";
import type {Runtime} from "./natsum-offline.js";
type Fields=Record<string,unknown>;
type NativeRemote={
  [method:string]:unknown;
  onDynamicFrame(arg:{sessionId:string;workspacePath:string}):Event<Fields>;
};

/** Only transports original DSH wire; the native gateway keeps its own method table and permissions. */
export function createDumpsRemoteHost(runtime:Runtime,post:(message:Fields)=>void,onError:(error:Error)=>void){
  const listeners=new Map<string,{dispose():void}>(),streams=new Map<string,string>(),requests=new Map<string,string>();
  let disposed=false;
  const bridge=createNatsumServiceBridge({executor:()=>"dsh",onError:error=>{
    if(disposed)return;
    onError(error);
    for(const [id,sessionId]of streams)post({type:"nativeFrame",sessionId,frame:{id,kind:"error",error:{message:error.message,code:"code" in error?error.code:"native_remote_transport"}}});
  }});
  const remote=bridge.service<NativeRemote>("nativeRemote");
  const releaseUnused=(sessionId:string)=>{
    if([...streams.values()].includes(sessionId))return;
    listeners.get(sessionId)?.dispose();listeners.delete(sessionId);
  };
  const listen=(sessionId:string)=>{
    if(listeners.has(sessionId))return;
    listeners.set(sessionId,remote.onDynamicFrame({sessionId,workspacePath:runtime.info.root})(frame=>{
      if(disposed)return;
      post({type:"nativeFrame",sessionId,frame});
      if((frame.kind==="end"||frame.kind==="error")&&typeof frame.id==="string"){streams.delete(frame.id);releaseUnused(sessionId);}
    }));
  };
  const invoke=(method:string,params:Fields)=>{
    const callback=remote[method];
    if(typeof callback!=="function")throw new Error("DSH 原生远程接口不可用");
    return callback(params) as Promise<unknown>;
  };
  return {
    fetch(route:string,init:RequestInit={}){
      if(disposed)return Promise.reject(new Error("DSH 远程连接已关闭"));
      const target=new URL(route,"http://natsum-native.invalid/");
      if(!route.startsWith("api/")||target.origin!=="http://natsum-native.invalid"||!target.pathname.startsWith("/api/")||target.hash)return Promise.reject(new Error("DSH 原生接口路径无效"));
      const sessionId=runtime.getView().sessionId,method=(init.method??"GET").toUpperCase();
      if(!["GET","HEAD","POST"].includes(method))return Promise.reject(new Error("DSH 原生 HTTP 方法无效"));
      const headers=new Headers(init.headers);
      headers.set("X-Natsum-Intent","1");headers.set("X-Natsum-Workspace",encodeURIComponent(runtime.info.root));headers.set("X-Natsum-Executor","dsh");
      headers.set("X-Natsum-Native-Session",encodeURIComponent(sessionId));headers.set("X-Natsum-Native-Route",encodeURIComponent(route));headers.set("X-Natsum-Native-Method",method);
      // Blob 和 Response.body 由浏览器/原 HTTP bridge 直接流转，不经 JSON、base64 或 arrayBuffer。
      return fetch(natsumPath("/natsum-files/v1/natsum/nativeFetch"),{...init,method:"POST",headers,body:method==="GET"||method==="HEAD"?undefined:init.body,
        credentials:natsumCredentials(),cache:"no-store",redirect:"error"});
    },
    async request(message:Fields){
      if(disposed)throw new Error("DSH 远程连接已关闭");
      const sessionId=typeof message.sessionId==="string"?message.sessionId:"";
      const method=typeof message.method==="string"?message.method:"";
      const params=message.params&&typeof message.params==="object"&&!Array.isArray(message.params)?message.params as Fields:{};
      // 这是载体控制表，不是业务远程方法允许表；业务 route 全由原 gateway 解析。
      if(!["describe","fetch","stream/open","stream/push","stream/end","stream/cancel","cancel"].includes(method))throw new Error("DSH 载体控制无效");
      const owner=typeof params.id==="string"?(streams.get(params.id)??requests.get(params.id)):undefined;
      if(owner&&owner!==sessionId||sessionId!==runtime.getView().sessionId&&owner!==sessionId)throw new Error("当前会话已切换");
      if(method==="stream/open"){
        if(typeof params.id!=="string")throw new Error("DSH 流标识无效");
        listen(sessionId);streams.set(params.id,sessionId);
      }
      if(method==="fetch"&&typeof params.requestId==="string")requests.set(params.requestId,sessionId);
      try{return await invoke(method,{...params,sessionId,workspacePath:runtime.info.root});}
      catch(error){if(method==="stream/open"&&typeof params.id==="string"){streams.delete(params.id);releaseUnused(sessionId);}throw error;}
      finally{
        if(method==="fetch"&&typeof params.requestId==="string")requests.delete(params.requestId);
        if(method==="stream/cancel"&&typeof params.id==="string"){streams.delete(params.id);releaseUnused(sessionId);}
      }
    },
    dispose(){
      if(disposed)return;disposed=true;
      for(const [id,sessionId]of streams)void invoke("stream/cancel",{id,sessionId,workspacePath:runtime.info.root}).catch(()=>{});
      streams.clear();requests.clear();for(const listener of listeners.values())listener.dispose();listeners.clear();bridge.dispose();
    },
  };
}
