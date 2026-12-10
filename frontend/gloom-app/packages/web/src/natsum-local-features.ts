import {localValue} from "./natsum-chat.js";
import type {Root} from "@gloom/ui";
import type {NatsumServiceBridge} from "./natsum-service-channel.js";
type Services=Parameters<typeof Root>[0]["services"];
const automationMethods=new Set(["listAutomations","listAllAutomations","createAutomation","updateAutomation","deleteAutomation","setAutomationEnabled","pauseAutomation","restartAutomation","runAutomationNow","listAutomationRuns","deleteAutomationRun"]);
// 新旧协议错位时 strict schema 会拒掉新增的根级字段（如删除链的 workspacePath），
// 报 "Invalid params — (root): Unrecognized key: …"。与 agent 的 compat 重试同款：
// 只省略报错点名的键重试一次，工作区身份由服务端按连接推断。
const unrecognizedKeys=(error:unknown):string[]=>{
 const message=error instanceof Error?error.message:String(error);
 // noUncheckedIndexedAccess 下 match[1]/list[1] 是 string|undefined：空组过滤掉，
 // 避免把 undefined 混进重试键列表（既有报错，task-5 期间顺手修净）。
 const keys=[...message.matchAll(/Unrecognized key[s]?:\s*"([^"]+)"/g)].map(match=>match[1]).filter((key):key is string=>typeof key==="string");
 const list=/Unrecognized keys?:\s*([a-zA-Z][\w]*(?:,\s*[a-zA-Z][\w]*)*)/.exec(message);
 if(list?.[1])keys.push(...list[1].split(/\s*,\s*/));
 return [...new Set(keys)];
};
export function localFeatureServices(original:Services,methods:Record<string,string[]>,refreshTasks:()=>Promise<void>,bridge?:NatsumServiceBridge,projectService?:Services["projectService"]):Partial<Services>{
 const proxy=(service:string,base:object={})=>new Proxy(base, {get(target,key){
  if(typeof key!=="string" || !methods[service]?.includes(key))return Reflect.get(target,key);
  const bound=bridge?Reflect.get(bridge.service(service),key) as (...args:unknown[])=>unknown:undefined;
  return async function(this:unknown,...args:unknown[]){
   const call=(used:unknown[])=>bound?Promise.resolve(bound.apply(this,used))
    :localValue<unknown>("gloom",{service,method:key,args:used});
   const finish=async(value:unknown)=>{
    if(service==="tasks" && !["listTaskMetas","getTaskMeta","previewArchivedTaskDeletion","previewArchivedTaskDeletions"].includes(key))await refreshTasks();
    if(value && typeof value==="object" && "__natsumBytes" in value && typeof (value as Record<string,unknown>).__natsumBytes==="string")return Uint8Array.from(atob((value as Record<string,unknown>).__natsumBytes as string),c=>c.charCodeAt(0));
    return value;
   };
   try{return await finish(await call(args));}
   catch(error){
    const keys=unrecognizedKeys(error);
    const first=args[0];
    if(!keys.length || !first || typeof first!=="object" || Array.isArray(first))throw error;
    const stripped={...(first as Record<string,unknown>)};
    for(const name of keys)delete stripped[name];
    return await finish(await call([stripped,...args.slice(1)]));
   }
  };
 }});
 const agent=new Proxy(bridge&&methods.agent?.length?bridge.service<Services["gloomAgentService"]>("agent"):original.gloomAgentService,{get(target,key){
  if(typeof key==="string" && automationMethods.has(key))
    return (...args:unknown[])=>localValue("gloom",{service:"automation",method:key,args});
  return Reflect.get(target,key);
 }});
 const connected:Partial<Services>={gloomTaskService:proxy("tasks",original.gloomTaskService),fileService:proxy("file"),memoryService:proxy("memory"),skillsService:proxy("skills"),commandsService:proxy("commands"),hooksService:proxy("hooks"),gloomAgentService:agent} as Partial<Services>;
 if(bridge){
  const namedOwners={session:"gloomSessionService"} as Record<string,string>;
  const composed=new Set(["tasks","agent","automation","project","platform","settings","providerSettings","runtime","nativeRemote","providerRuntime","windowProjectChanges"]);
  // describe 只公布已装配的 owner。按原 ServiceAccessor 命名直连整个服务，新增工厂不用再补前端方法表。
  for(const [service,members]of Object.entries(methods)){
   if(!members.length||composed.has(service)||!/^[a-z][A-Za-z0-9]*$/.test(service))continue;
   Object.assign(connected,{[namedOwners[service]??service+"Service"]:bridge.service(service)});
  }
  if(projectService&&methods.remoteProject?.length&&methods.windowProjectChanges?.length){
   const directory:NonNullable<Services["windowProjectDirectory"]>={
    projectService,remoteProjectService:bridge.service("remoteProject"),changesService:bridge.service("windowProjectChanges"),
   };
   Object.assign(connected,{windowProjectDirectory:directory});
  }
 }
 return connected;
}

