import type {Root} from "@gloom/ui";
import type {NatsumServiceBridge} from "./natsum-service-channel.js";
type Services=Parameters<typeof Root>[0]["services"];
const automationMethods=new Set(["listAutomations","listAllAutomations","createAutomation","updateAutomation","deleteAutomation","setAutomationEnabled","pauseAutomation","restartAutomation","runAutomationNow","listAutomationRuns","deleteAutomationRun"]);
export function localFeatureServices(methods:Record<string,string[]>,bridge:NatsumServiceBridge,projectService:Services["projectService"],workspace:string):Partial<Services>{
  const agent=bridge.service<Services["gloomAgentService"]>("agent");
  const automation=bridge.service("automation");
  const tasks=bridge.service<Services["gloomTaskService"]>("tasks");
  const connected:Partial<Services>={
    gloomAgentService:new Proxy(agent,{get(target,key){
      return Reflect.get(typeof key==="string"&&automationMethods.has(key)?automation:target,key);
    }}),
    gloomTaskService:new Proxy(tasks,{get(target,key){
      const member=Reflect.get(target,key);
      // 事件必须原样返回同步 Disposable，不能经 async 包装。只对旧版删除协议明确拒收的冗余根字段兼容。
      if(typeof key!=="string"||!/^(deleteTask|previewArchivedTaskDeletions?|permanentlyDeleteArchivedTask|executeArchivedTaskDeletion|deleteArchivedTasks?)$/.test(key))return member;
      return async (...args:unknown[])=>{
        try{return await member(...args);}
        catch(error){
          const first=args[0];
          if(!(error instanceof Error)||!/\(root\): Unrecognized keys?: "?workspacePath"?\s*$/i.test(error.message)
            ||!first||typeof first!=="object"||!("workspacePath" in first)||first.workspacePath!==workspace)throw error;
          const {workspacePath,...payload}=first;
          return member(payload,...args.slice(1));
        }
      };
    }}),
  };
  const namedOwners={session:"gloomSessionService"} as Record<string,string>;
  const composed=new Set(["tasks","agent","automation","project","platform","setting","providerSettings","runtime","nativeRemote","providerRuntime","windowProjectChanges"]);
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
 return connected;
}

