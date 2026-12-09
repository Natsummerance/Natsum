// The original Host owns project deletion admission; the CLI storage owner
// still performs all busy/reference checks and its existing atomic deletion.
import {originalDeletableDirectories} from './upstream-services.mjs';
export function createNativeStoragePolicy({projects,data}){
 return {authorizePurge:async({workspace,sessionIds=[],directories=[]})=>{
  const repository=await projects(),rows=await data();
  const all=repository.readTree({includeDeleted:true,includeTasks:false}).projects;
  const removed=all.filter(project=>project.deleted&&(!project.hostId||project.hostId==='local'));
  const refs=removed.flatMap(project=>rows.readProjectTaskRefs(project.id));
  const requested=new Set(sessionIds);
  const survivors=refs.filter(row=>!requested.has(row.taskId)||row.workspacePath!==workspace.workspacePath).map(row=>row.cwd);
  // Match the original single-project deletion admission. Other removed
  // projects remain restorable and still protect their shared root data.
  const allowedPaths=new Set(removed.flatMap(project=>[...originalDeletableDirectories(repository,rows,[project.id],survivors).values()].flat()));
  const allowedSessions=new Set(refs.filter(row=>row.workspacePath===workspace.workspacePath).map(row=>row.taskId));
  return {sessionIds:sessionIds.filter(sid=>allowedSessions.has(sid)),
   directories:directories.filter(row=>!row.workspaceIdentity&&allowedPaths.has(row.workspacePath))};
 }};
}
