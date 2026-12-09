import {localValue} from "./natsum-chat.js";
import type {Root} from "@gloom/ui";
type Services=Parameters<typeof Root>[0]["services"];
const automationMethods=new Set(["listAutomations","listAllAutomations","createAutomation","updateAutomation","deleteAutomation","setAutomationEnabled","pauseAutomation","restartAutomation","runAutomationNow","listAutomationRuns","deleteAutomationRun"]);
export function localFeatureServices(original:Services,methods:Record<string,string[]>,refreshTasks:()=>Promise<void>):Partial<Services>{
 const proxy=(service:string,base:object={})=>new Proxy(base, {get(target,key){
  if(typeof key!=="string" || !methods[service]?.includes(key))return Reflect.get(target,key);
  return async(...args:unknown[])=>{
   const value=await localValue<unknown>("gloom",{service,method:key,args});
   if(service==="tasks" && !["listTaskMetas","getTaskMeta","previewArchivedTaskDeletion","previewArchivedTaskDeletions"].includes(key))await refreshTasks();
   if(value && typeof value==="object" && "__natsumBytes" in value && typeof value.__natsumBytes==="string")return Uint8Array.from(atob(value.__natsumBytes),c=>c.charCodeAt(0));
   return value;
  };
 }});
 const agent=new Proxy(original.gloomAgentService,{get(target,key){
  if(typeof key==="string" && automationMethods.has(key))
    return (...args:unknown[])=>localValue("gloom",{service:"automation",method:key,args});
  return Reflect.get(target,key);
 }});
 return {gloomTaskService:proxy("tasks",original.gloomTaskService),fileService:proxy("file"),memoryService:proxy("memory"),skillsService:proxy("skills"),commandsService:proxy("commands"),hooksService:proxy("hooks"),gloomAgentService:agent} as Partial<Services>;
}

