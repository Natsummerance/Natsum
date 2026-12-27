// Private composition of original Host factories over the existing registry.
// This module creates no database, Agent process, cloud account or sandbox.
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {AsyncLocalStorage} from 'node:async_hooks';
import {createAppControlService,createAppControlDiscoveryDirectory,createPluginHostQueriesClient,
 createWindowHostExtensions,createGenUiService,createPluginUiBridgeService,createPluginUiSamplingService,
 createPluginUiAppToolsService,createPluginUiAccountBindings,GEN_UI_OUTPUT_DIRECTORY,selectGenUiModelContext,
 gloomMcpUiSamplingParamsSchema,gloomMcpUiCancelSamplingParamsSchema,gloomMcpUiSamplingResultSchema} from './dist/upstream-host.mjs';

const privatePorts=new WeakMap();
function requireMethod(owner,method,label){
 if(typeof owner?.[method]!=='function')throw Object.assign(Error('Original Electron Host owner is missing: '+label+'.'+method),{code:'electron_host_owner_missing'});
}
export const getNatsumElectronHostPorts=registry=>privatePorts.get(registry);

export {createNatsumHostModelView} from './host-model-view.mjs';

// sessionsBackend binds the extension only after checking the grant and host
// generation. Keep that binding out of the renderer-facing Agent channel. A
// connection string in a command is never enough to enter this private path.
function createBoundAppControl(deps,requestPrivate){
 const bindings=new WeakMap(),active=new AsyncLocalStorage();
 const agent=new Proxy(deps.agent,{get(target,key){
  if(key!=='sendConversationCommandV4')return Reflect.get(target,key);
  return params=>{
   const binding=active.getStore(),envelope=params.envelope;
   if(!binding)return target.sendConversationCommandV4(params);
   binding.assertCurrent();
   const pluginId=binding.inputSource.pluginId;
   const connection=params.__gloomTrustedV4Connection;
   const create=envelope.type==='createSession';
   const input=create?envelope.payload.firstInput:envelope.payload;
   if(binding.signal.aborted||binding.sourceServerId!=='local'||params.workspaceIdentity||
      connection?.clientMode!=='desktop-continuous'||connection.connectionId!==binding.connectionId||
      !/^extension-host:[0-9]+:/.test(binding.connectionId)||binding.connectionId.replace(/^extension-host:[0-9]+:/,'')!==pluginId||
      binding.clientId!=='extension:'+pluginId||envelope.clientId!=='local:client:'+binding.clientId||
      (!create&&envelope.type!=='sendText')||input?.source?.kind!=='extension'||input.source.pluginId!==pluginId)
    throw Object.assign(Error('Extension input binding expired or mismatched'),{code:'untrusted_extension_source'});
   const {source,...clean}=input;
   return requestPrivate('appControl.command',[{
    workspacePath:params.workspacePath,connectionId:binding.connectionId,
    ...(create?{projectId:params.projectId}:{}),
    envelope:{...envelope,payload:create?{...envelope.payload,firstInput:clean}:clean},
   }]);
  };
 }});
 const original=createAppControlService({...deps,agent});
 const control={...original.control};
 for(const method of ['createSession','sendToSession']){
  control[method]=(context,...args)=>active.run(bindings.get(context),()=>original.control[method](context,...args));
 }
 return {...original,control,async bindClient(binding){
  const context=await original.bindClient(binding);
  if(binding.inputSource?.kind==='extension')bindings.set(context,binding);
  return context;
 }};
}

// The page never supplies a source, instance credential or model state. Only
// the original renderer can present its current Main registration over IPC.
function bindSandboxInput({genUi,pluginUiBridge,requestPrivate,readAccount,invalidators}){
 const active=new Map();
 const pendingSamples=new Set();
 let epoch=0,disposed=false;
 const invalidate=()=>{
  epoch++;active.clear();
  for(const controller of pendingSamples)controller.abort();
 };
 invalidators.add(invalidate);
 const digest=html=>createHash('sha256').update(html).digest('hex');
 function check(ok){
  if(!ok)throw Object.assign(Error('原生交互页面或会话已切换，请重新打开页面'),{code:'inactive_sandbox'});
 }
 const prepare=(kind,service)=>async params=>{
  const generation=epoch;
  const account=await readAccount();
  check(generation===epoch&&!disposed);
  const handle=await service.prepareSandbox(params);
  const {sandboxId,initId,instance}=handle;
  check(generation===epoch&&!disposed);
  const {workspacePath,sessionId,workspaceIdentity}=params;
  const scope={workspacePath,sessionId,...(workspaceIdentity?{workspaceIdentity}:{})};
  const binding={kind,scope,initId,account,...(kind==='pluginUi'
   ?{instance,pluginId:params.pluginId,serverName:params.serverName,scopeId:params.scopeId}
   :{path:params.path,htmlHash:digest(params.html)})};
  if((active.get(sandboxId)?.initId??-1)<initId)active.set(sandboxId,binding);
  return handle;
 };
 const send=kind=>async input=>{
  check(input&&Object.keys(input).every(k=>['workspacePath','sessionId','sandboxId','initId','requestId','text','title','attachments'].includes(k)));
  const {workspacePath,sessionId,sandboxId,initId,requestId,text,title,attachments}=input;
  const bound=active.get(sandboxId);
  check(bound?.kind===kind&&bound.initId===initId&&bound.scope.workspacePath===workspacePath&&
   bound.scope.sessionId===sessionId&&!bound.scope.workspaceIdentity);
  const target={workspacePath,sessionId,requestId,text,account:bound.account};
  if(kind==='pluginUi'){
   const {pluginId,serverName,scopeId,instance}=bound;
   check(title===undefined);
   await pluginUiBridge.validateInstance({...bound.scope,pluginId,serverName,instance});
   target.binding={kind,pluginId,scopeId};
   if(attachments?.length)target.attachments=attachments;
  }else{
   check(!attachments?.length);
   const {path,htmlHash}=bound;
   const document=await genUi.readDocument({...bound.scope,path});
   check(document.path===path&&digest(document.html)===htmlHash);
   target.binding={kind,path,...(title!==undefined?{title}:{})};
   // Only this view's model-visible state can accompany this follow-up.
   const state=await genUi.getState({...bound.scope,path});
   if(state)target.genUiContext=selectGenUiModelContext([{path,state}]);
  }
  const current=await readAccount();
  check(active.get(sandboxId)===bound&&JSON.stringify(current)===JSON.stringify(bound.account));
  return requestPrivate('sandbox.command',[target]);
 };
 const forget=method=>async params=>{
  // recycleInstance is conditional: the native SDK can refuse while busy.
  const result=await pluginUiBridge[method](params);
  if(method==='recycleInstance'&&!result)return result;
  for(const [id,bound] of active)if(bound.kind==='pluginUi'&&bound.instance.token===params.instance.token)active.delete(id);
  return result;
 };
 const sampling=cancel=>async params=>{
  const {workspacePath,workspaceIdentity,...input}=params;
  check(!workspaceIdentity);
  const schema=cancel?gloomMcpUiCancelSamplingParamsSchema:gloomMcpUiSamplingParamsSchema;
  const {sessionId,pluginId,serverName,instance,operationId,request}=schema.parse({
   ...input,workspace:{workspacePath,workspaceKey:workspacePath}});
  const bound=[...active.values()].find(row=>row.kind==='pluginUi'&&row.instance.token===instance.token);
  check(bound&&bound.pluginId===pluginId&&bound.serverName===serverName&&!bound.scope.workspaceIdentity&&
   bound.scope.workspacePath===workspacePath&&bound.scope.sessionId===sessionId&&
   ['runtimeId','generation','appIdentity'].every(key=>instance[key]===bound.instance[key]));
  const current=await readAccount();
  check([...active.values()].includes(bound)&&JSON.stringify(current)===JSON.stringify(bound.account));
  const target={operation:cancel?'cancelSampling':'sample',workspacePath,sessionId,account:bound.account,
   binding:{kind:'pluginUi',instance:bound.instance,pluginId,serverName},operationId,...(!cancel?{request}:{})};
  if(cancel)return requestPrivate('sandbox.command',[target]);
  const controller=new AbortController();
  pendingSamples.add(controller);
  // Match Gloom's 60s model deadline plus 5s for the transport. A lost
  // connection is ambiguous. Cancel this operation but never submit it again.
  const timer=setTimeout(()=>controller.abort(),65000);
  try{
   const reply=await requestPrivate('sandbox.command',[target],controller.signal);
   check([...active.values()].includes(bound));
   return gloomMcpUiSamplingResultSchema.parse(reply);
  }catch(error){
   if(!error?.status){
    const {request:_,...cancelTarget}=target;
    void requestPrivate('sandbox.command',[{...cancelTarget,operation:'cancelSampling'}],AbortSignal.timeout(5000))
     .catch(()=>{});
   }
   throw error;
  }finally{clearTimeout(timer);pendingSamples.delete(controller)}
 };
 return {
  pluginUiSampling:createPluginUiSamplingService({sample:sampling(false),cancelSampling:sampling(true)}),
  genUi:{...genUi,prepareSandbox:prepare('genUi',genUi),sendNatsumFollowUp:send('genUi'),
   async releaseNatsumSandbox({sandboxId,initId}){
    const bound=active.get(sandboxId);
    if(bound?.kind==='genUi'&&bound.initId===initId)active.delete(sandboxId);
   },
   dispose(){disposed=true;invalidate();invalidators.delete(invalidate);genUi.dispose();}},
  pluginUiBridge:{...pluginUiBridge,prepareSandbox:prepare('pluginUi',pluginUiBridge),sendNatsumFollowUp:send('pluginUi'),
   closeInstance:forget('closeInstance'),recycleInstance:forget('recycleInstance')},
 };
}

export function createNatsumElectronHostPorts({registry,agent,models,workspace,profile,appConfigDir=join(profile,'.gloom/v2'),sourceServerId='local',
 requestPrivate,resolveSource,navigation,taskRows,readAccount}){
 if(privatePorts.has(registry))return privatePorts.get(registry);
 for(const [owner,method,label]of [[registry.project,'readTree','project'],[registry.project,'prepareSession','project'],
  [registry.tasks,'listTaskList','tasks'],[registry.tasks,'getTaskMeta','tasks'],[models,'getView','models'],[agent,'readSession','agent']])requireMethod(owner,method,label);
 if(typeof requestPrivate!=='function'||typeof readAccount!=='function')throw Error('Capability-bound private request and real account owner required');
 const creation={
  findCreationReceipts:input=>requestPrivate('project.findCreationReceipts',[input]),
  reserveFork:target=>requestPrivate('project.reserveFork',[target]),
 };
 const appControl=createBoundAppControl({sourceServerId,projects:registry.project,tasks:registry.tasks,agent,models,
  controller:registry.windowController,navigation,
  discovery:createAppControlDiscoveryDirectory({sourceServerId,projects:registry.project,
   ...(registry.remoteProject?{remoteProjects:registry.remoteProject}:{}),...(resolveSource?{resolveSource}:{})}),
  prepareCreation:input=>registry.project.prepareSession(input),...creation,
 },requestPrivate);
 const queries=createPluginHostQueriesClient({
  async getPluginManagementClient(){return {async request(method,params,schema){
   if(method!=='plugins/readUserOptions')throw Error('Unexpected private plugin query');
   return schema.parse(await requestPrivate('plugins.readUserOptions',[params]));
  }};},
  async getExistingClient(target){return {async request(method,params,schema){
   if(method!=='plugins/mentionItems')throw Error('Unexpected existing-session plugin query');
   // The original Agent query owns its existing-only session/MCP check. Missing
   // native adapter errors propagate, rather than fabricating unsupported data.
   const result=await agent.getPluginMentionItems({...target,...params});
   if(result?.supported===false)throw Object.assign(Error('Native plugin mention query was not advertised'),{code:-32601});
   return schema.parse(result?.supported===true?{items:result.items}:result);
  }};},
 });
 const userOptionsReader={readPluginUserOptions:params=>queries.readPluginUserOptions(params)};
 const accountBindings=createPluginUiAccountBindings({readAccount,
  open:params=>agent.openMcpUiInstance(params),close:params=>agent.closeMcpUiInstance(params)});
 const ownedRuntimes=new Set(),invalidators=new Set();
 function invalidateAccount(){for(const clear of invalidators)clear();accountBindings.invalidate();}
 function sandboxServices(registerSandbox){
  if(typeof registerSandbox!=='function')throw Object.assign(Error('Original Main sandbox registration owner required'),{code:'electron_main_owner_missing'});
  const genUi=createGenUiService({stateRoot:join(appConfigDir,'gen-ui-state'),outputRoot:join(appConfigDir,GEN_UI_OUTPUT_DIRECTORY),registerSandbox});
  const pluginUiBridge=createPluginUiBridgeService({registerSandbox,
   openInstance:params=>accountBindings.open(params),closeInstance:params=>accountBindings.close(params),
   ...Object.fromEntries(['validateMcpUiInstance','recycleMcpUiInstance','readMcpResource','callMcpToolForUi','cancelMcpToolCallForUi','readMcpResourceForUi','listMcpResourcesForUi','listMcpResourceTemplatesForUi','subscribeMcpResourceForUi','unsubscribeMcpResourceForUi','listPluginUiSurfaces'].map(method=>[
    {validateMcpUiInstance:'validateInstance',recycleMcpUiInstance:'recycleInstance'}[method]??method,(...args)=>agent[method](...args)]))});
  return {...bindSandboxInput({genUi,pluginUiBridge,requestPrivate,readAccount,invalidators}),
   pluginUiAppTools:createPluginUiAppToolsService(Object.fromEntries(['registerAppToolsForUi','unregisterAppToolsForUi','claimAppToolCallForUi','resolveAppToolCallForUi'].map(method=>[method,params=>agent[method](params)])))};
 }
 const ports={appControl:{service:appControl,sourceServerId},userOptionsReader,models,creation,
  attachSandbox:registerSandbox=>sandboxServices(registerSandbox),
  /** Requires the actual Main IPC/Sandbox bridge; never an empty callback. */
  attachMain({postToMain,registerSandbox}){
   if(typeof postToMain!=='function'||typeof registerSandbox!=='function')throw Object.assign(Error('Original Main MessagePort and sandbox registration owner required'),{code:'electron_main_owner_missing'});
   if(typeof taskRows?.read!=='function'||typeof taskRows?.subscribe!=='function')throw Object.assign(Error('Original WindowController task-row producer required'),{code:'electron_host_controller_owner_missing'});
   requireMethod(registry.pluginManagement,'listPlugins','pluginManagement');
   const extensions=createWindowHostExtensions({pluginManagement:registry.pluginManagement,agent,taskRows,
    registerSandbox,inventoryWorkspacePath:workspace,userOptionsReader,appControl:ports.appControl,
    projects:registry.project,modelSelection:models,dataDir:join(appConfigDir,'extensions'),postToMain});
   const sandbox=sandboxServices(registerSandbox),{genUi}=sandbox;
   const services={extensions:extensions.service,extensionViews:extensions.viewsService,extensionGrants:extensions.grantsService,
    ...sandbox};
   const runtime={services,receiveControl:(...args)=>extensions.receiveControl(...args),announceReady:()=>extensions.announceReady(),
    refreshInventory:change=>extensions.refreshInventory(change),dispose(){extensions.dispose();genUi.dispose();ownedRuntimes.delete(runtime);}};
   ownedRuntimes.add(runtime);return runtime;
  },
  invalidateAccount,
  dispose(){for(const runtime of [...ownedRuntimes])runtime.dispose();invalidateAccount();privatePorts.delete(registry);},
 };
 privatePorts.set(registry,ports);return ports;
}
