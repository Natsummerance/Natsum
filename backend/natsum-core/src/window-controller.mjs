// Only scope/transport composition. Original WindowHostControllerRuntime,
// Projection, SessionsIndexObserver and ProjectTreeActivity own all behavior.
import {createHash,randomUUID} from 'node:crypto';
import {realpathSync} from 'node:fs';
import {isAbsolute} from 'node:path';
import {localCall,runtimeState} from './local-dispatch.mjs';
import {createWindowHostControllerRuntime,createWebRemoteProjectTreeActivityBridge,createNatsumServiceBridge} from './upstream-window-controller.mjs';
export const windowControllerMethods=['previewArchivedTaskDeletion','previewArchivedTaskDeletions','permanentlyDeleteArchivedTask','deleteArchivedTask','deleteArchivedTasks','listTaskList','getTaskMeta','mutateTask','subscribeControllerV4','resyncControllerV4','unsubscribeControllerV4','onDynamicControllerFrame','onDynamicTaskUnreadSignal','onDynamicTasksRemovedSignal','setProjectDisplayOrder'];

export function createNatsumWindowController({workspace,readProjects,call=localCall,getAccount=()=>runtimeState.account,
 getClientMode=()=>runtimeState.clientMode??'desktop-continuous',resolveRemoteSource,onError=()=>{},onProjectChange=()=>{runtimeState.historyRevision++;}}){
 const owners=new Map();
 let closed=false;
 const canonical=value=>{if(typeof value!=='string'||!isAbsolute(value))return null;try{return realpathSync(value);}catch{return null;}};
 const launch=canonical(workspace);
 if(!launch)throw Error('Controller launch workspace is unavailable');
 const ownerKey=account=>account?createHash('sha256').update(account.cookie).digest('hex'):'local';
 function createOwner(account){
  const sources=new Map();
  const bridges=new Set();
  function allowed(path){
   if(path===launch)return true;
   return readProjects().some(project=>!project.deleted&&(!project.hostId||project.hostId==='local')&&project.roots.some(root=>canonical(root.rootPath)===path));
  }
  function source(scope){
   if(scope?.workspaceIdentity)return resolveRemoteSource?.(scope,account)??null;
   const path=canonical(scope?.workspacePath);
   if(!path||!allowed(path))return null;
   const key=path+'\0'+(scope.workspaceIdentity??'');
   if(sources.has(key))return sources.get(key);
   const bridge=createNatsumServiceBridge({request:(action,params,signal)=>call(action,params,account,path,signal),onError});
   bridges.add(bridge);
   const resolved={scope:{kind:'local',workspacePath:path,...(scope.workspaceIdentity?{workspaceIdentity:scope.workspaceIdentity}:{})},
    taskService:bridge.service('tasks'),agentService:bridge.service('agent'),sourceAvailability:'online'};
   sources.set(key,resolved);return resolved;
  }
  const runtime=createWindowHostControllerRuntime({createId:randomUUID,
   readHostTaskList:query=>source({workspacePath:launch}).taskService.listTaskList(query),
   resolveSource:source,onSourceError:(_scope,_operation,error)=>onError(error)});
  const projectActivity=createWebRemoteProjectTreeActivityBridge({readRows:runtime.readTaskRows,subscribeRows:runtime.subscribeTaskRows,notifyProjectChange:onProjectChange});
  const attachments=new Map();
  let retainedMobile;
  function attachment(mode){
   if(attachments.has(mode))return attachments.get(mode);
   const desktop=mode==='desktop-continuous';
   if(!desktop&&!retainedMobile)retainedMobile=projectActivity.retain();
   const value=runtime.createAttachmentService(desktop,desktop?{onProjectDisplayOrder:order=>projectActivity.setProjectOrder(order)}:{});
   attachments.set(mode,value);return value;
  }
  return {runtime,projectActivity,attachment,dispose(){for(const value of attachments.values())value.dispose();retainedMobile?.dispose();runtime.dispose();for(const bridge of bridges)bridge.dispose();sources.clear();}};
 }
 function current(){
  if(closed)throw Error('Window Controller disposed');
  const account=getAccount(),key=ownerKey(account);
  if(!owners.has(key))owners.set(key,createOwner(account));
  return owners.get(key);
 }
 const service=Object.fromEntries(windowControllerMethods.map(method=>[method,(...args)=>current().attachment(getClientMode())[method](...args)]));
 return {service,
  hostTaskRows(account=getAccount()){
   if(closed)throw Error('Window Controller disposed');
   const key=ownerKey(account);if(!owners.has(key))owners.set(key,createOwner(account));
   const owner=owners.get(key),assertCurrent=()=>{if(closed||owners.get(key)!==owner)throw Object.assign(Error('Window Controller account generation changed'),{code:'controller_account_changed'});};
   return {read(){assertCurrent();return owner.runtime.readTaskRows();},subscribe(listener){assertCurrent();return owner.runtime.subscribeTaskRows(listener);}};
  },
  decorateProject(base){return new Proxy(base,{get(target,property,receiver){if(property==='readTree')return (...args)=>current().projectActivity.decorate(base).readTree(...args);const value=Reflect.get(target,property,receiver);return typeof value==='function'?value.bind(target):value;}});},
  disconnectAccount(account){const key=ownerKey(account);owners.get(key)?.dispose();owners.delete(key);},
  dispose(){if(closed)return;closed=true;for(const owner of owners.values())owner.dispose();owners.clear();},
 };
}
