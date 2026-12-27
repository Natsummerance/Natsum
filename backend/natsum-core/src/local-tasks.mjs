// Reuse Gloom's task organization repository; conversation contents stay in Natsum history.
import {TaskIndexRepo} from "./upstream-services.mjs";
import {localCall} from "./local-dispatch.mjs";
import {createHash} from "node:crypto";
export const taskMethods=["listTaskMetas","getTaskMeta","renameTask","setTaskPinned","setTaskUnread","archiveTask","unarchiveTask","deleteTask","previewArchivedTaskDeletion","previewArchivedTaskDeletions","permanentlyDeleteArchivedTask"];
// Conversation organization is metadata only — Natsum history owns every turn.
// These are the methods this worker answers, and exactly the set the Python
// server falls back to when no native adapter advertises them. Keep it equal to
// native_services.ORGANIZATION; backend/natsum-service/test_local_task_metas.py
// asserts both sides so the two cannot drift apart.
export const organizationMethods=["listTaskMetas","getTaskMeta","renameTask","setTaskPinned","setTaskUnread","archiveTask","unarchiveTask","deleteTask"];
export function createLocalTasks(workspace){
 const repo=new TaskIndexRepo(undefined,"local");
 async function tree(){return (await repo.getProjectRepository()).readTree({includeDeletedTasks:true});}
 async function organizationMeta(id){return (await tree()).tasks.find(row=>row.workspacePath===workspace && row.taskId===id) || null;}
 let summaries=new Map();
 // History is read first and stands alone: it is the only conversation store, so
 // its failure is a real failure. The organization index is derived from it and
 // may fail independently without invalidating what history already answered.
 async function readHistory(){
  const sessions=[];
  for(let offset=0;;offset+=200){
   const {value}=await (await localCall("history",{op:"list",offset,limit:200})).json();
   sessions.push(...value.sessions);
   if(value.sessions.length<200)break;
  }
  return sessions;
 }
 async function sync(sessions){
  // History retains fractional milliseconds for optimistic concurrency.
  // The Gloom index accepts only integer milliseconds and a native mode.
  // applyCliFacts keeps an existing presentation (including its own mode).
  for(const row of sessions)await repo.applyCliFacts({meta:{
   taskId:row.id,traceId:row.id,title:row.title,workspacePath:workspace,
   createdAt:Math.trunc(row.createdAt),updatedAt:Math.trunc(row.updatedAt),mode:"guarded",provider:"gloom",
  }});
 }
 // Only a conversation the history still lists is live organization metadata. An
 // index row whose history row is gone (purged) or not written yet must not
 // resurface as a saved conversation; a soft delete stays a delete.
 const live=rows=>{const known=new Set(summaries.keys());return rows.filter(row=>known.has(row.taskId));};
 // Degraded answer used only when the index itself is unreadable. It carries the
 // wire fields the frontend merges over a history summary, minus the flags the
 // index would have supplied.
 const historyMetas=()=>[...summaries.values()].map(row=>({taskId:row.id,title:row.title,workspacePath:workspace,createdAt:row.createdAt,updatedAt:row.updatedAt,archived:false,pinned:false}));
 async function preview(id){
  const meta=await organizationMeta(id),summary=summaries.get(id);
  return {sessionId:id,revision:createHash('sha256').update(JSON.stringify([id,summary?.turnCount,summary?.updatedAt,!!meta?.archived])).digest('hex'),sessionIds:summary?[id]:[],forks:[],retainedArtifacts:[],deletedFiles:0,incomplete:false,completed:!summary,...(!summary?{blockedReason:'not-found'}:!meta?.archived?{blockedReason:'not-archived'}:{})};
 }
 return async(method,args)=>{
  const sessions=await readHistory();
  summaries=new Map(sessions.map(row=>[row.id,row]));
  // The derived index is best effort for read-only conversation queries: history
  // already answered, so an unreadable index must not empty the saved list.
  // Mutations still need the index and keep reporting their real error.
  try{await sync(sessions);}
  catch(error){if(!organizationMethods.includes(method))throw error;}
  const params=args[0] || {},target={taskId:params.taskId,workspacePath:workspace};
  if(method==="listTaskMetas"){
   try{
    const rows=await tree();
    return [...live(rows.tasks).filter(row=>row.workspacePath===workspace),...(rows.deletedTasks||[]).filter(row=>row.workspacePath===workspace).map(row=>({taskId:row.taskId,deleted:true})),...(await repo.listPermanentlyDeletedTaskIds({workspacePath:workspace})).map(taskId=>({taskId,deleted:true}))];
   }catch{return historyMetas();}
  }
  if(method==="previewArchivedTaskDeletions")return {results:await Promise.all((params.tasks || []).map(async item=>({preview:await preview(item.taskId)})))};
  if(typeof target.taskId!=="string" || !target.taskId || target.taskId.length>256)throw Error("Invalid conversation ID");
  let meta;
  try{meta=await organizationMeta(target.taskId);}
  catch(error){
   if(method!=="getTaskMeta")throw error;
   return historyMetas().find(row=>row.taskId===target.taskId) || null;
  }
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
