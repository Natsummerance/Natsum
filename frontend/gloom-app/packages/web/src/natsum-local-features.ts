import {localValue} from "./natsum-chat.js";
import type {Root} from "@gloom/ui";
import type {NatsumServiceBridge} from "./natsum-service-channel.js";
type Services=Parameters<typeof Root>[0]["services"];
const automationMethods=new Set(["listAutomations","listAllAutomations","createAutomation","updateAutomation","deleteAutomation","setAutomationEnabled","pauseAutomation","restartAutomation","runAutomationNow","listAutomationRuns","deleteAutomationRun"]);
export function localFeatureServices(original:Services,methods:Record<string,string[]>,refreshTasks:()=>Promise<void>,bridge?:NatsumServiceBridge,projectService?:Services["projectService"]):Partial<Services>{
 const proxy=(service:string,base:object={})=>new Proxy(base, {get(target,key){
  if(typeof key!=="string" || !methods[service]?.includes(key))return Reflect.get(target,key);
  if(bridge)return Reflect.get(bridge.service(service),key);
  return async(...args:unknown[])=>{
   const value=await localValue<unknown>("gloom",{service,method:key,args});
   if(service==="tasks" && !["listTaskMetas","getTaskMeta","previewArchivedTaskDeletion","previewArchivedTaskDeletions"].includes(key))await refreshTasks();
   if(value && typeof value==="object" && "__natsumBytes" in value && typeof value.__natsumBytes==="string")return Uint8Array.from(atob(value.__natsumBytes),c=>c.charCodeAt(0));
   return value;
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

