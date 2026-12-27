import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createNatsumElectronOwnerTransport} from '../backend/natsum-electron/owner-transport.mjs';
import {createNatsumElectronHostPorts} from '../backend/natsum-electron/host-ports.mjs';
import {createNatsumElectronServiceRegistry,getNatsumElectronRegistryPorts} from '../backend/natsum-electron/service-registry.mjs';
const {owner:context,model,prompt,followup,held}=JSON.parse(readFileSync(0,'utf8'));
const owner=createNatsumElectronOwnerTransport(context);
const {workspace,profile}=owner.context;
const ports=getNatsumElectronRegistryPorts(createNatsumElectronServiceRegistry({request:owner.request,workspace}));
const commands=[];
const requestPrivate=async(method,args)=>{
 if(method==='appControl.command'){
  const {envelope,connectionId}=args[0];
  // Identity belongs to WindowHost, not the extension's submitted payload.
  assert.equal(envelope.payload.source,undefined);
  assert.equal(envelope.payload.firstInput?.source,undefined);
  commands.push(connectionId);
 }
 try{return await owner.requestPrivate(method,args);}
 catch(error){console.error(method,error.code,error.message);throw error;}
};
const host=createNatsumElectronHostPorts({registry:ports.services,agent:ports.services.agent,workspace,profile,
 models:{getView:()=>requestPrivate('modelSelection.getView',[])},requestPrivate,
 readAccount:()=>requestPrivate('account.getIdentity',[])});
try{
 const service=host.appControl.service;
 const bind=async(pluginId,write=true,gen=19)=>service.bindClient({
  kind:'client',clientId:'extension:'+pluginId,connectionId:'extension-host:'+gen+':'+pluginId,
  sourceServerId:'local',signal:new AbortController().signal,assertCurrent(){},
  ...(write?{inputSource:{kind:'extension',pluginId}}:{}),
 });
 const firstPlugin='first@fixture',nextPlugin='second@fixture';
 const ctx=await bind(firstPlugin);
 const {projects}=await service.control.listProjects(ctx,{});
 const project=projects[0].project;
 const input={requestId:'fixture',project,prompt,model};
 await assert.rejects(service.control.createSession(await bind(firstPlugin,false),input),{code:'unavailable'});
 assert.equal(commands.length,0);
 const nextCtx=await bind(firstPlugin,true,20);
 const [first,duplicate]=await Promise.all([
  service.control.createSession(ctx,input),service.control.createSession(nextCtx,input),
 ]);
 assert.equal(first.creation,'created');
 assert.equal(first.firstInput,'accepted');
 assert.equal(first.delivery,'start_now');
 assert.equal(duplicate.firstInput,'accepted');
 assert.equal(duplicate.session.sessionId,first.session.sessionId);
 assert.equal(duplicate.operation.commandId,first.operation.commandId);
 const send={requestId:'fixture',session:first.session,prompt:followup};
 const [a,b]=await Promise.all([bind(nextPlugin),bind(nextPlugin,true,21)]);
 const [second,retry]=await Promise.all([service.control.sendToSession(a,send),service.control.sendToSession(b,send)]);
 assert.equal(second.admission,'accepted');
 if(held)assert.equal(second.delivery,'queued');
 else assert.ok(['queued','start_now'].includes(second.delivery));
 assert.notEqual(second.operation.commandId,first.operation.commandId);
 assert.equal(retry.admission,'accepted');
 assert.equal(retry.operation.commandId,second.operation.commandId);
 assert.deepEqual(commands.sort(),['extension-host:19:first@fixture','extension-host:19:second@fixture',
  'extension-host:20:first@fixture','extension-host:21:second@fixture']);
 console.log(JSON.stringify({session:first.session.sessionId,project:project.projectId,
  delivery:second.delivery,ids:[first.operation.commandId,second.operation.commandId]}));
}finally{host.dispose();ports.dispose();}
