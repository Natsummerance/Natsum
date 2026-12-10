import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,rm,realpath} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createNatsumWindowController,windowControllerMethods} from '../src/window-controller.mjs';
import {createServiceEvents} from '../src/service-events.mjs';
import {buildSessionsIndexFrames} from '../src/native-projection.mjs';
import {Emitter,ProxyChannel} from '../src/upstream-window-controller.mjs';

const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function until(predicate){for(let i=0;i<40;i++){if(await predicate())return;await pause(25);}assert.ok(await predicate(),'event not delivered');}
test('original 15-member Controller uses the scoped channel, native index frames, mutations and mobile project-order policy',async t=>{
 try {
 const workspace=await realpath(await mkdtemp(join(tmpdir(),'natsum-controller-')));t.after(()=>rm(workspace,{recursive:true,force:true}));
 let mode='desktop-continuous';const account={userId:1,origin:'https://fixture.invalid',cookie:'fixture-private-cookie'};
 const workspaceEvents=new Emitter(),indexEvents=new Emitter(),restart=new Emitter(),lifecycle=new Emitter();
 const calls=[],errors=[];let pinned=false,archived=false;
 const meta=()=>({taskId:'session-a',traceId:'session-a',title:'Fixture title',workspacePath:workspace,createdAt:1000,updatedAt:2000,mode:'guarded',pinned,archived});
 const tasks={
  listTasks:async()=>archived?[]:[meta()],listPinnedTasks:async()=>pinned&&!archived?[meta()]:[],listArchivedTasks:async()=>archived?[meta()]:[],
  listPermanentlyDeletedTaskIds:async()=>[],listTaskList:async()=>({items:[meta()],total:1,hasMore:false}),getTaskMeta:async()=>meta(),
  setTaskPinned:async params=>{pinned=params.pinned;return meta();},archiveTask:async()=>{archived=true;return meta();},unarchiveTask:async()=>{archived=false;return meta();},
  previewArchivedTaskDeletion:async()=>({sessionId:'session-a',revision:'fixture-revision',sessionIds:['session-a'],forks:[],retainedArtifacts:[],deletedFiles:0,incomplete:false,completed:false}),
  onDynamicWorkspaceEvent:()=>workspaceEvents.event,
 };
 const summary={sessionId:'session-a',workspaceId:workspace,title:'Fixture title',phase:'running',sessionEnded:false,hasBackgroundWork:true,lastActivityAt:2000,createdAt:1000,
  pendingInteraction:{interactionId:'permission-a',kind:'permission'},pendingInteractionSummary:{permissionCount:1,userInputCount:0}};
 const agent={
  async subscribeSessionsIndexV4(){
   const subscriptionId='index-a';const wires=buildSessionsIndexFrames({snapshot:{protocolVersion:1,workspaceId:workspace,logEpoch:'index-epoch',sessions:[summary]},subscriptionId,seq:1,sentAt:2000});
   for(const wire of wires)indexEvents.fire(wire);
   return {ack:{subscriptionId,mode:'snapshot',logEpoch:'index-epoch'}};
  },resyncSessionsIndexV4:async()=>({}),unsubscribeSessionsIndexV4:async()=>{},
  onDynamicSessionsIndexFrame:()=>indexEvents.event,onAgentRuntimeRestarted:restart.event,onAgentRuntimeLifecycle:lifecycle.event,
 };
 const services={tasks,agent};const allowed=Object.fromEntries(Object.entries(services).map(([key,value])=>[key,Object.keys(value)]));
 const events=createServiceEvents(services,{ProxyChannel,allowed,checkPaths:async()=>{}});t.after(()=>events.dispose());
 const call=async(action,params,boundAccount,boundWorkspace)=>{
  calls.push({action,service:params.service,method:params.method,account:boundAccount.userId,workspace:boundWorkspace});
  try{return Response.json({value:params.service==='events'?await events.call(params.method,params.args):await services[params.service][params.method](...(params.args??[]))});}
  catch(error){return Response.json({error:{code:'fixture_error',message:error.message}},{status:400});}
 };
 const controller=createNatsumWindowController({workspace,readProjects:()=>[],call,getAccount:()=>account,getClientMode:()=>mode,onError:error=>errors.push(error)});t.after(()=>{try{controller.dispose();}catch(error){console.error("DISPOSE",error.stack);throw error;}});
 assert.deepEqual(Object.keys(controller.service).sort(),[...windowControllerMethods].sort());assert.equal(windowControllerMethods.length,15);
 const frames=[];const stop=controller.service.onDynamicControllerFrame()(frame=>frames.push(frame));t.after(()=>stop.dispose());
 const subscribed=await controller.service.subscribeControllerV4({topic:'controller/tasks-index'});
 const query={kind:'all',workspaceScopes:[{workspacePath:workspace}],sortBy:'updated'};
 assert.equal((await controller.service.listTaskList(query)).total,1);
 await until(()=>frames.some(frame=>frame.payload?.kind==='deltas'));
 await until(async()=>(await controller.service.listTaskList(query)).items[0]?.liveStatus==='waiting');
 const row=(await controller.service.listTaskList(query)).items[0];
 await until(()=>controller.decorateProject({readTree:async()=>({projects:[],tasks:[meta()],hosts:[]})})!=null);
 assert.equal(row.liveStatus,'waiting');
 const pinnedMeta=await controller.service.mutateTask({address:{taskId:'session-a',workspacePath:workspace},mutation:{kind:'pin',pinned:true}});
 assert.equal(pinnedMeta.pinned,true);
 await controller.service.setProjectDisplayOrder({order:[{hostId:'local',projectId:'desktop-project'}]});
 const project=controller.decorateProject({readTree:async()=>({projects:[],tasks:[meta()],hosts:[]})});
 assert.deepEqual((await project.readTree()).projectOrder,[{hostId:'local',projectId:'desktop-project'}]);
 mode='web-remote-replayable';await controller.service.setProjectDisplayOrder({order:[{hostId:'local',projectId:'mobile-change'}]});
 assert.deepEqual((await project.readTree()).projectOrder,[{hostId:'local',projectId:'desktop-project'}]);
 mode='desktop-continuous';await controller.service.unsubscribeControllerV4({subscriptionId:subscribed.ack.subscriptionId});
 assert.ok(calls.every(call=>call.account===1&&call.workspace===workspace));assert.deepEqual(errors,[]);
 } catch(error){console.error(error.stack);throw error;}
});
