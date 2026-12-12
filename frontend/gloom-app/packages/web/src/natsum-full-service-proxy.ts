import type {Root} from "@gloom/ui";
import type {NatsumServiceBridge} from "./natsum-service-channel.js";
import {natsumServiceSlots} from "./natsum-service-slots.js";
type Services=Parameters<typeof Root>[0]["services"];

/** Transport coverage only: unavailable owners must return their actual integration error. */
export function createNatsumFullServiceProxy(bridge:NatsumServiceBridge,overrides:Partial<Services>):Services {
  let directory:Services["windowProjectDirectory"];
  const cache=new Map<string,object>();
  const retired=(key:PropertyKey)=>key==="highspeedCardService"||key==="marketingTouchService";
  // 这七组服务由 Electron 的 MessagePort 注入，Web 和 Pocket 按原可选服务处理。
  // HTTP 没有原生插件进程，不能替它订阅 Window Host 的事件。
  const desktop = new Set(["extensionsService","extensionViewsService","extensionGrantsService",
    "genUiService","pluginUiBridgeService","pluginUiSamplingService","pluginUiAppToolsService"]);
  const slot=(key:string):unknown=>{
      if(desktop.has(key))return Reflect.get(overrides,key);
      // 已删除的商业服务没有 HTTP owner。允许上游用 typeof 检测可选功能，
      // 避免代理凭空生成一个方法，点击后才报“服务未连接”。
      if(retired(key))return undefined;
      if(key==="usageStatsService"||key==="codingPlanSubscriptionService")
        return Reflect.get(overrides,key);
      if(!Object.hasOwn(natsumServiceSlots,key))return Reflect.get(overrides,key);
      const service=natsumServiceSlots[key as keyof typeof natsumServiceSlots];
      if(service){
        if(cache.has(key))return cache.get(key);
        const original=Reflect.get(overrides,key),fallback=bridge.service<Record<string,unknown>>(service);
        const target=original&&typeof original==="object"?new Proxy(original,{get(owner,member){
          if(member==="then")return undefined;
          const value=Reflect.get(owner,member,owner);return value===undefined?Reflect.get(fallback,member):value;
        }}):fallback;
        cache.set(key,target);return target;
      }
      // 原 Directory 是三个独立 owner 的聚合，不能误当一个 RPC service。
      return directory??=(Object.freeze({projectService:overrides.windowProjectDirectory?.projectService??slot("projectService"),
        remoteProjectService:overrides.windowProjectDirectory?.remoteProjectService??slot("remoteProjectService"),
        changesService:overrides.windowProjectDirectory?.changesService??bridge.service("windowProjectChanges")})) as NonNullable<Services["windowProjectDirectory"]>;
  };
  return new Proxy(overrides,{
    get(target,key){
      return typeof key==="string"?slot(key):Reflect.get(target,key);
    },
    has(target,key){return !retired(key)&&(Reflect.has(target,key)||typeof key==="string"&&Object.hasOwn(natsumServiceSlots,key));},
    ownKeys(target){return [...new Set([...Reflect.ownKeys(target),...Object.keys(natsumServiceSlots)])].filter(key=>!retired(key));},
    getOwnPropertyDescriptor(target,key){if(retired(key))return undefined;return Reflect.getOwnPropertyDescriptor(target,key)??(typeof key==="string"&&Object.hasOwn(natsumServiceSlots,key)?{configurable:true,enumerable:true,value:slot(key)}:undefined);},
  }) as Services;
}
