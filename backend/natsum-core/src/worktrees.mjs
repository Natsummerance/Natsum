// Port assembly for the unchanged original worktree and project-data owners.
import {randomUUID} from 'node:crypto';
import {createManagedWorktreeServices,createWorktreeRemovalGate,createGitWorktreeRepo,createGitCommandProvider,
 walkStorageRoot,createProjectDataPort,getWorkspaceCheckpointDirectory,setDataBaseDir} from './upstream-worktree.mjs';
import {localCall,runtimeState} from './local-dispatch.mjs';

export {createWorktreeRemovalGate};
export function createNatsumWorktreeServices({profile,workspace,repository,terminalService,removalGate,
 call=localCall,afterChange,reportActivity,hasTerminalsUnder,releaseSessionsUnder}){
 if(!removalGate)throw Error('The terminal and native owners must share the worktree removal gate');
 setDataBaseDir(profile);
 const native=async(method,params)=>(await(await call('gloom',{service:'agent',method,args:[params],executor:runtimeState.executor},runtimeState.account,params.workspacePath??workspace)).json()).value;
 const original=createManagedWorktreeServices({repository,
  git:createGitWorktreeRepo({commandProvider:createGitCommandProvider(),dataBaseDir:()=>profile}),removalGate,
  runtime:{
   hasTerminalsUnder:hasTerminalsUnder??(async path=>(await terminalService.listTerminalIdsUnderPath({path})).length>0),
   releaseSessionsUnder:releaseSessionsUnder??(async directory=>(await(await call('nativeStorage',{method:'releaseSessionsUnderDirectory',params:{directory}},runtimeState.account,workspace)).json()).value),
   async measureDirectory(path){let bytes=0,lastModifiedAt=null;const errors=[];
    await walkStorageRoot({rootPath:path,concurrency:2,onEntry:entry=>{bytes+=entry.bytes;lastModifiedAt=Math.max(lastModifiedAt??0,entry.mtimeMs);},onError:error=>errors.push(error)});
    if(errors.length)throw Object.assign(Error('Worktree directory could not be measured completely'),{code:errors[0].code});
    return {bytes,lastModifiedAt};
   },
  },
  agent:{supportsWorktreeCwd:target=>native('supportsWorktreeCwd',target),
   // The private HTTP operation grants host provenance server-side. A browser
   // cannot turn an ordinary V4 envelope into a trusted cwd override.
   sendCommand:async command=>(await(await call('worktreeCommand',{...command,executor:runtimeState.executor},runtimeState.account,command.workspacePath)).json()).value,
   queryCommandResult:target=>native('queryCommandResult',target)},
  ...(afterChange?{afterChange}:{}),...(reportActivity?{reportActivity}:{})});
 return {managedWorktree:original.worktrees,managedWorktreeInventory:original.inventory};
}

export function createNatsumProjectDataPort({profile,workspace,call=localCall}){
 setDataBaseDir(profile);
 const native=async(method,params)=>(await(await call('nativeStorage',{method,params},runtimeState.account,workspace)).json()).value;
 return createProjectDataPort({agent:{
  measure:params=>native('measureSessionData',params),
  purge:params=>native('purgeSessionData',params),
 },checkpointDirectory:path=>getWorkspaceCheckpointDirectory(path)});
}

// Only the trusted Python owner can enter this bridge (ServiceWorker op), never
// the public generic service channel. It retains the original gate's register →
// check → settle semantics while an operation crosses the process boundary.
export function createWorktreeSessionGateBridge({removalGate,repository}){
 const operations=new Map();let closed=false;
 return {
  async begin({sessionId,workspacePath,cwd}){
   if(closed)throw Error('Worktree gate is closed');
   if(typeof sessionId!=='string'||!sessionId)throw Error('Session id required');
   const token=randomUUID();let start,fail,finish;
   const ready=new Promise((resolve,reject)=>{start=resolve;fail=reject;});
   const done=new Promise(resolve=>{finish=resolve;});
   operations.set(token,finish);
   void removalGate.runSessionOperation(sessionId,async()=>cwd??(await repository()).readTaskCwd({taskId:sessionId,workspacePath}),
    async()=>{start(token);await done;}).catch(fail).finally(()=>operations.delete(token));
   return ready;
  },
  end(token){const finish=operations.get(token);if(!finish)throw Error('Unknown worktree operation');finish();operations.delete(token);},
  dispose(){closed=true;for(const finish of operations.values())finish();operations.clear();},
 };
}
