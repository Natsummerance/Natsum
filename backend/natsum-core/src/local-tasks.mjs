// Reuse Gloom's task organization repository; conversation contents stay in Natsum history.
import {TaskIndexRepo} from "./upstream-services.mjs";
import {localCall} from "./local-dispatch.mjs";
import {createHash} from "node:crypto";
export const taskMethods=["listTaskMetas","getTaskMeta","renameTask","setTaskPinned","setTaskUnread","archiveTask","unarchiveTask","deleteTask","previewArchivedTaskDeletion","previewArchivedTaskDeletions","permanentlyDeleteArchivedTask"];
export function createLocalTasks(workspace){
 const repo=new TaskIndexRepo(undefined,"local");
 async function tree(){return (await repo.getProjectRepository()).readTree({includeDeletedTasks:true});}
 async function organizationMeta(id){return (await tree()).tasks.find(row=>row.workspacePath===workspace && row.taskId===id) || null;}
 let summaries=new Map();
 async function sync(){
  summaries=new Map();
  for(let offset=0;;offset+=200){
   const {value}=await (await localCall("history",{op:"list",offset,limit:200})).json();
   for(const row of value.sessions){summaries.set(row.id,row);await repo.applyCliFacts({meta:{taskId:row.id,traceId:row.id,title:row.title,workspacePath:workspace,createdAt:row.createdAt,updatedAt:row.updatedAt,mode:"default",provider:"gloom"}});}
   if(value.sessions.length<200)break;
  }
 }
 async function preview(id){
  const meta=await organizationMeta(id),summary=summaries.get(id);
  return {sessionId:id,revision:createHash('sha256').update(JSON.stringify([id,summary?.turnCount,summary?.updatedAt,!!meta?.archived])).digest('hex'),sessionIds:summary?[id]:[],forks:[],retainedArtifacts:[],deletedFiles:0,incomplete:false,completed:!summary,...(!summary?{blockedReason:'not-found'}:!meta?.archived?{blockedReason:'not-archived'}:{})};
 }
 return async(method,args)=>{
  await sync();
  const params=args[0] || {},target={taskId:params.taskId,workspacePath:workspace};
  if(method==="listTaskMetas"){
   const rows=await tree();
   return [...rows.tasks.filter(row=>row.workspacePath===workspace),...(rows.deletedTasks||[]).filter(row=>row.workspacePath===workspace).map(row=>({taskId:row.taskId,deleted:true})),...(await repo.listPermanentlyDeletedTaskIds({workspacePath:workspace})).map(taskId=>({taskId,deleted:true}))];
  }
  if(method==="previewArchivedTaskDeletions")return {results:await Promise.all((params.tasks || []).map(async item=>({preview:await preview(item.taskId)})))};
  if(typeof target.taskId!=="string" || !target.taskId || target.taskId.length>256)throw Error("Invalid conversation ID");
  const meta=await organizationMeta(target.taskId);
  if(method==="getTaskMeta")return meta;
  if(method==="previewArchivedTaskDeletion")return preview(target.taskId);
  if(method==="permanentlyDeleteArchivedTask"){
   const current=await preview(target.taskId);
   if(current.blockedReason)return {sessionId:target.taskId,status:'blocked',sessionIds:[],retainedArtifacts:0,reason:current.blockedReason};
   if(params.revision!==current.revision)throw Error("Conversation changed since deletion preview");
   if(!await repo.reservePermanentDeletion(target))throw Error("Conversation is not archived");
   try{
    const summary=summaries.get(target.taskId);
    await localCall('history',{op:'purge',sessionId:target.taskId,expectedTurnCount:summary.turnCount,expectedUpdatedAt:summary.updatedAt});
    await repo.completePermanentDeletion(target,[target.taskId]);
    return {sessionId:target.taskId,status:'deleted',sessionIds:[target.taskId],retainedArtifacts:0};
   }catch(error){await repo.releasePermanentDeletion(target);throw error;}
  }
  if(!meta)throw Error("Conversation not found");
  if(method==="renameTask"){
   if(typeof params.title!=="string" || !params.title.trim() || params.title.length>512)throw Error("Invalid conversation title");
   await localCall('history',{op:'title',sessionId:target.taskId,title:params.title.trim(),source:'custom'});
   await repo.applyCliFacts({meta:{...meta,title:params.title.trim()},titleSource:"custom"});
   return organizationMeta(target.taskId);
  }
  if(method==="deleteTask"){await repo.applyCliDeletion(target);return null;}
  if(method==="setTaskPinned"){
   if(typeof params.pinned!=="boolean")throw Error("Invalid pin state");
   await repo.updateTaskState({...target,patch:{pinned:params.pinned}});return organizationMeta(target.taskId);
  }
  if(method==="setTaskUnread"){
   if(typeof params.unread!=="boolean")throw Error("Invalid unread state");
   if(!params.unread && typeof params.expectedUnreadAt==="number")await repo.clearTaskUnreadIfMatches({...target,expectedUnreadAt:params.expectedUnreadAt});
   else await repo.updateTaskState({...target,patch:{unreadAt:params.unread?Date.now():undefined}});
   return organizationMeta(target.taskId);
  }
  if(method==="archiveTask" || method==="unarchiveTask"){await repo.updateTaskState({...target,patch:{archived:method==="archiveTask"}});return organizationMeta(target.taskId);}
  throw Error("Unsupported conversation operation");
 };
}
