import type {Root} from "@gloom/ui";
import type {NatsumServiceBridge} from "./natsum-service-channel.js";
import {natsumServiceSlots} from "./natsum-service-slots.js";
type Services=Parameters<typeof Root>[0]["services"];

/** Transport coverage only: unavailable owners must return their actual integration error. */
export function createNatsumFullServiceProxy(bridge:NatsumServiceBridge,overrides:Partial<Services>):Services {
  let directory:Services["windowProjectDirectory"];
  const cache=new Map<string,object>();
  const slot=(key:string):unknown=>{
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
    has(target,key){return Reflect.has(target,key)||typeof key==="string"&&Object.hasOwn(natsumServiceSlots,key);},
    ownKeys(target){return [...new Set([...Reflect.ownKeys(target),...Object.keys(natsumServiceSlots)])];},
    getOwnPropertyDescriptor(target,key){return Reflect.getOwnPropertyDescriptor(target,key)??(typeof key==="string"&&Object.hasOwn(natsumServiceSlots,key)?{configurable:true,enumerable:true,value:slot(key)}:undefined);},
  }) as Services;
}
