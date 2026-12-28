// Original Bot state, provider transports, permissions and task queue remain in createBotsService.
import {createBotsService,BotsRepo,setDataBaseDir,createNatsumModelService} from './upstream-bots.mjs';
import {createNatsumServiceBridge} from './upstream-window-controller.mjs';
import {localCall,runtimeState} from './local-dispatch.mjs';

export function createNatsumBotsServices({profile,workspace,projectService,remoteProjectService,credentialService,
 broadcastService,settingService,readProjectTree,remoteWorkspaceService,modelSelectionService,request=localCall,runStartupBackgroundTasks=true,onError}){
 setDataBaseDir(profile);
 const taskWorkspaces=new Map(),eventWorkspaces=new Map();
 const tree=async()=>readProjectTree?await readProjectTree():await projectService.readTree({includeDeleted:true,includeDeletedTasks:true});
 const scope=async value=>{
  if(value&&typeof value==='object'&&typeof value.workspacePath==='string')return value.workspacePath;
  const id=typeof value==='string'?value:value?.taskId??value?.sessionId;
  if(id){
   if(taskWorkspaces.has(id))return taskWorkspaces.get(id);
   const row=(await tree()).tasks.find(task=>task.taskId===id);if(row?.workspacePath){taskWorkspaces.set(id,row.workspacePath);return row.workspacePath;}
  }
  return workspace;
 };
 const bridge=createNatsumServiceBridge({executor:()=>runtimeState.executor,onError,request:async(action,body,signal)=>{
  const event=body.service==='events'?body.args?.[0]:undefined;
  const selected=event?eventWorkspaces.get(event.id)??await scope(event.arg):await scope(body.args?.[0]);
  if(event&&body.method==='subscribe')eventWorkspaces.set(event.id,selected);
  const response=await request(action,body,undefined,selected,signal);
  if(response.ok){
   if(event&&body.method==='unsubscribe')eventWorkspaces.delete(event.id);
   if(body.service==='tasks'&&['createTask','resumeTask','forkTask'].includes(body.method)){
    const result=await response.clone().json();const id=result.value?.taskId??result.value?.session?.sessionId;
    if(typeof id==='string')taskWorkspaces.set(id,selected);
    // A newly bound IM sender does not inherit the desktop user's automatic
    // workspace grant. Resume/fork and explicit host choices are untouched.
    if(body.method==='createTask'&&typeof id==='string'){
     const state=(await(await request('modes',{sessionId:id,op:'get'},undefined,selected,signal)).json()).value;
     if(state.revision===0&&state.permissions?.currentValue!=='read-only')
      await request('modes',{sessionId:id,op:'permission',value:'read-only',expectedRevision:0},undefined,selected,signal);
    }
   }
  }
  return response;
 }});
 const models=modelSelectionService??{getView:async input=>{
  // 和现有 Composer 读取同一真实目录/账号上下文，不只展示 Personal Registry 的子集。
  const response=await request('models',{},undefined,workspace);
  const result=await response.json();if(!response.ok||!Array.isArray(result.value?.models))throw Error(result.error?.message??'Bot 模型目录读取失败');
  const view=createNatsumModelService(result.value.models);
  const settings=await settingService.get(),preferred=settings.nativeModelSelection;
  if(preferred)view.modelSelectionService.applyNatsumSelection(preferred);
  return view.modelSelectionService.getView(input);
 }};
 const bots=createBotsService({hostManagesTaskMode:true,repo:new BotsRepo(),projectService,remoteProjectService,ownerHostId:'local',credentialService,
  gloomTaskService:bridge.service('tasks'),broadcastService,settingService,modelSelectionService:models,remoteWorkspaceService,runStartupBackgroundTasks});
 return {services:{bots},async dispose(){await bots.disposeAllAndWait();bridge.dispose();taskWorkspaces.clear();eventWorkspaces.clear();}};
}
