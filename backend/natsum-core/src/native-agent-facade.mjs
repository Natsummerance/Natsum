// The complete original Agent factory and protocol client. Only process
// acquisition is injected; original methods, queues, subscriptions and codecs
// remain in the pinned source. NativeActors still owns the actual processes.
import {randomUUID} from 'node:crypto';
import {createGloomAgentService,createGloomAgentConnectionScope,GloomProtocolClient,Emitter} from './upstream-services.mjs';
import {localCall,runtimeState,withLocalAccount} from './local-dispatch.mjs';
import {encodeServiceWire,decodeServiceWire} from './service-wire.mjs';
import {createAttachmentScopes} from './service-events.mjs';

const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function compatible(value){
 if(!value||typeof value!=='object')return value;
 if(Array.isArray(value))return value;
 const result={...value};
 for(const key of ['snapshot','params'])if(result[key])result[key]=compatible(result[key]);
 // The source facade has the same typed contract under its upstream branding.
 // Actual kernel identity stays ZCode in NativeActors/Runs/capabilities.
 if(result.protocol?.name==='ZCode Protocol'&&result.protocol.version===1)
  result.protocol={...result.protocol,name:'Gloom Protocol'};
 return result;
}

function manager({workspace,lane,account}){
 const restarted=new Emitter(),lifecycle=new Emitter(),exited=new Emitter(),startup=new Emitter();
 let row,opening;
 const call=async body=>(await(await localCall('nativeClient',{lane,...body},body.op==='request'?runtimeState.account:account,workspace)).json()).value;
 async function create(){
  const clientId=randomUUID(),message=new Emitter(),closed=new Emitter();let disposed=false,cursor=0;
  const facts=await call({op:'subscribe',clientId});cursor=facts.cursor;
  const transport={kind:'memory',onMessage:message.event,onClose:closed.event,
   async send(frame){
    if(disposed)throw Error('Original native connection is closed');
    if(!frame.method){await call({op:'respond',clientId,...frame});return;}
    try{
     const result=await call({op:'request',clientId,method:frame.method,params:frame.params??{}});
     if(frame.id!==undefined)message.fire({id:frame.id,result:compatible(result)});
   }catch(error){if(frame.id!==undefined)message.fire({id:frame.id,error:{code:typeof error.details?.code==='number'?error.details.code:-32000,message:error.message,data:error.details?.data??{code:error.code}}});else throw error;}
   },
   dispose(){if(disposed)return;disposed=true;closed.fire({reason:'Natsum observer released'});void call({op:'dispose',clientId}).catch(()=>{});},
   async disposeAndWait(){transport.dispose();},
  };
  const client=new GloomProtocolClient(transport);
  const identity={workspaceKey:workspace,identity:facts.identity,generation:facts.generation,processId:facts.processId};
  client.storageStartup.onDidChange(state=>startup.fire({workspaceKey:workspace,snapshot:{generation:identity.generation,state}}));
  row={client,identity,workspace:{workspacePath:workspace},transport,clientId};
  lifecycle.fire({workspaceKey:workspace,workspacePath:workspace,state:'available',runtimeIdentity:identity});
  void(async()=>{
   try{while(!disposed){
    const page=await call({op:'poll',clientId,after:cursor});
    for(const frame of page.events){withLocalAccount(account,()=>message.fire(compatible(frame.value)),{
     executor:'zcode',clientMode:runtimeState.clientMode,nativeAttachmentId:runtimeState.nativeAttachmentId,
     nativeClientId:clientId,...(frame.value.id!==undefined?{nativeHostRequestId:frame.value.id}:{})});cursor=frame.sequence;}
    if(!page.events.length)await pause(30);
   }}catch(error){if(!disposed){disposed=true;closed.fire({reason:error.message});
   // Retire the dead observer before announcing it: mark the client disposed and
   // drop the row, so the next getClient() subscribes afresh instead of handing
   // out this closed transport ("Original native connection is closed" forever).
   if(row&&row.client===client)row.client.dispose();
   row=undefined;
   // Best-effort release of the server-side subscription row (transport.dispose()
   // already short-circuited on the closure flag, so notify the owner directly).
   void call({op:'dispose',clientId}).catch(()=>{});
   lifecycle.fire({workspaceKey:workspace,workspacePath:workspace,state:'unavailable',runtimeIdentity:identity});exited.fire({workspaceKey:workspace,workspacePath:workspace,reason:error.code??'connection_closed'});}}
  })();
  return client;
 }
 return {
  onRuntimeRestarted:restarted.event,onRuntimeLifecycle:lifecycle.event,onRuntimeExited:exited.event,onStorageStartupChanged:startup.event,
  async getClient(){if(row&&!row.client.isDisposed)return row.client;return opening??=(create().finally(()=>{opening=undefined;}));},
  getExistingClient(){return row&&!row.client.isDisposed?row.client:undefined;},
  getClientId(){return row?.clientId;},
  async getRuntimeIdentity(){return row?.identity;},
  listManagedProcesses(){return row&&!row.client.isDisposed?[{...row,workspaceKey:workspace}]:[];},
  getRuntimeWorkspaces(){return row&&!row.client.isDisposed?[row.workspace]:[];},
  getStorageStartupState(){return row&&!row.client.isDisposed?{generation:row.identity.generation,state:row.client.storageStartup.snapshot??null}:null;},
  isSharedRuntime(){return false;},markReady(){},
  async disposeWorkspace(){row?.transport.dispose();row=undefined;},
  disposeAll(){row?.transport.dispose();row=undefined;},
  async disposeAllAndWait(){row?.transport.dispose();row=undefined;},
 };
}

export function createNativeAgentFacadeOwner({workspace,readModelView,prepareSessionCreation,prepareForkCreation,resolveSessionDirectories,prepareProjectExecution,
 readHostPorts,readSubagents,readBots,readAppControl,onSessionChanged}){
 const owners=new Map();
 function owner(){
  const account=runtimeState.account;
  const key=JSON.stringify([account?.origin??null,account?.userId??null]);
  if(owners.has(key))return owners.get(key);
  const managers=Object.fromEntries(['chat','plugin','mcp-status'].map(lane=>[lane,manager({workspace,lane,account})]));
  const browser=async(method,params,signal)=>{
   const clientId=runtimeState.nativeClientId??managers.chat.getClientId();
   if(!clientId)throw Error('Original Browser client is not connected');
   const request={clientId,method,params:encodeServiceWire(params),correlationId:randomUUID(),
    ...(runtimeState.nativeHostRequestId?{id:runtimeState.nativeHostRequestId}:{ambient:true})};
   const cancel=()=>{void localCall('nativeClient',{...request,op:'hostCancel'},runtimeState.account,workspace).catch(()=>{});};
   signal?.throwIfAborted();signal?.addEventListener('abort',cancel,{once:true});
   try{
    const response=await localCall('nativeClient',{...request,op:'browser'},runtimeState.account,workspace,signal);
    return decodeServiceWire((await response.json()).value);
   }finally{signal?.removeEventListener('abort',cancel);}
  };
  const service=createGloomAgentService({__natsumProcessManagers:managers,
   browserControlExecutor:{list:params=>browser('list',params),execute:params=>browser('execute',params)},
   ...(readHostPorts?{credentialCipherProvider:Object.fromEntries(['encrypt','decrypt'].map(method=>[method,async value=>{
    const ports=readHostPorts();await ports.ensureCredentialReady();return ports.credentialCipherProvider[method](value);
   }]))}:{}),
   ...(readSubagents?{prepareRuntimeWorkspace:target=>readSubagents().prepareRuntimeState(target),
    readSubagentRuntimeConfig:target=>readSubagents().readRuntimeConfig(target)}:{}),
   ...(readBots?{topicResourceValidator:(request,signal)=>readBots().validateTopicResource({...request,signal}),
    topicResourceExecutor:(request,signal)=>readBots().readTopicResource({...request,signal}),
    channelReplyExecutor:request=>readBots().replyToChannel(request)}:{}),
   ...(readAppControl?{resolveAppControlService:()=>readAppControl(),appControlSourceServerId:'local'}:{}),
   ...(process.platform==='win32'?{cuaOperationStateReporter:{onStateChanged:event=>{
    void browser('cuaState.report',{event}).catch(error=>console.warn('Original CUA Host reporter unavailable',{code:error.code}));
   }}}:{}),
   __natsumReadOnlySessionClient:(_params,readOnly)=>readOnly(),
   modelSelectionReadinessSource:{getView:async()=>{const view=await readModelView();return {...view,providers:view.providers.map(provider=>({...provider,models:provider.models.filter(model=>model.config.natsumLoaded!==false)})).filter(provider=>provider.models.length)};}},prepareSessionCreation,prepareForkCreation,resolveSessionDirectories,prepareProjectExecution,
   resolveReplyLanguage:()=>null,sessionRuntimePreferencesAuthority:'local',
   resolveSessionRuntimePreferences:async()=>{
    const settings=await readHostPorts().settingService.get();
    return {askUserQuestionAutoResolutionEnabled:settings.askUserQuestionAutoResolutionEnabled!==false,
     memoryEnabled:settings.memoryEnabled===true,nativeSearchEnhancementsEnabled:settings.nativeSearchEnhancementsEnabled!==false,
     toolSearchMode:settings.toolSearchMode??'auto',totalTokensReminderEnabled:settings.totalTokensReminderEnabled===true,
     agentAlwaysBackgroundEnabled:settings.agentAlwaysBackgroundEnabled!==false};
   }});
   const value={service,managers,scopes:createAttachmentScopes(),browser};owners.set(key,value);return value;
 }
 function scoped(run){
  const value=owner(),attachment=runtimeState.nativeAttachmentId,mode=runtimeState.clientMode;
  const key=JSON.stringify([mode,attachment??null]);
  return value.scopes.use(key,mode==='web-remote-replayable'&&!!attachment,()=>{
   const account=runtimeState.account;
   const scope=createGloomAgentConnectionScope(value.service,
    {connectionId:randomUUID(),clientMode:mode,role:attachment?'terminal-client':'trusted-host-relay'});
   return {service:scope.service,dispose:()=>withLocalAccount(account,()=>scope.dispose(),
    {executor:'zcode',clientMode:mode,nativeAttachmentId:attachment})};
  },run);
 }
 return {
  methods(){return Object.keys(owner().service).filter(key=>key!=='disposeAllAndWait');},
  call(method,args){return scoped(async({scope:{service}})=>{
   if(typeof service[method]!=='function')throw Error('Unknown original Agent method');
   const result=await service[method](...args);
   if(onSessionChanged&&(['createSession','forkSession'].includes(method)||method==='sendConversationCommandV4'&&
    ['createSession','forkAssistant','createSelectionSideSession'].includes(args[0]?.envelope?.type)&&['accepted','duplicate'].includes(result?.status)))
    await onSessionChanged();
   return result;
  });},
  events(create,method,args){return scoped(row=>(row.events??=create(row.scope.service)).call(method,args));},
  prepareSession:target=>prepareSessionCreation(target),
  async navigate(input){
   input.binding.assertCurrent();input.binding.signal.throwIfAborted();
   const result=await owner().browser('appControl.openSession',{session:input.session,
    ...(input.uiTarget?{uiTarget:input.uiTarget}:{}),binding:{connectionId:input.binding.connectionId,
     sourceServerId:input.binding.sourceServerId,...(input.binding.uiTarget?{uiTarget:input.binding.uiTarget}:{})}},input.binding.signal);
   input.binding.assertCurrent();input.binding.signal.throwIfAborted();return result;
  },
  async dispose(){for(const value of owners.values()){await value.scopes.dispose();await value.service.disposeAllAndWait();}owners.clear();},
 };
}
