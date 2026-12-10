// Private composition of original Host factories over the existing registry.
// This module creates no database, Agent process, cloud account or sandbox.
import {join} from 'node:path';
import {createAppControlService,createAppControlDiscoveryDirectory,createPluginHostQueriesClient,
 createWindowHostExtensions,createGenUiService,createPluginUiBridgeService,createPluginUiSamplingService,
 createPluginUiAppToolsService,createPluginUiAccountBindings,GEN_UI_OUTPUT_DIRECTORY} from './dist/upstream-host.mjs';

const privatePorts=new WeakMap();
function requireMethod(owner,method,label){
 if(typeof owner?.[method]!=='function')throw Object.assign(Error('Original Electron Host owner is missing: '+label+'.'+method),{code:'electron_host_owner_missing'});
}
export const getNatsumElectronHostPorts=registry=>privatePorts.get(registry);

export {createNatsumHostModelView} from './host-model-view.mjs';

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
 const appControl=createAppControlService({sourceServerId,projects:registry.project,tasks:registry.tasks,agent,models,
  controller:registry.windowController,navigation,
  discovery:createAppControlDiscoveryDirectory({sourceServerId,projects:registry.project,
   ...(registry.remoteProject?{remoteProjects:registry.remoteProject}:{}),...(resolveSource?{resolveSource}:{})}),
  prepareCreation:input=>registry.project.prepareSession(input),...creation,
 });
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
 const ownedRuntimes=new Set();
 function sandboxServices(registerSandbox){
  if(typeof registerSandbox!=='function')throw Object.assign(Error('Original Main sandbox registration owner required'),{code:'electron_main_owner_missing'});
  const genUi=createGenUiService({stateRoot:join(appConfigDir,'gen-ui-state'),outputRoot:join(appConfigDir,GEN_UI_OUTPUT_DIRECTORY),registerSandbox});
  const pluginUiBridge=createPluginUiBridgeService({registerSandbox,
   openInstance:params=>accountBindings.open(params),closeInstance:params=>accountBindings.close(params),
   ...Object.fromEntries(['validateMcpUiInstance','recycleMcpUiInstance','readMcpResource','callMcpToolForUi','cancelMcpToolCallForUi','readMcpResourceForUi','listMcpResourcesForUi','listMcpResourceTemplatesForUi','subscribeMcpResourceForUi','unsubscribeMcpResourceForUi','listPluginUiSurfaces'].map(method=>[
    {validateMcpUiInstance:'validateInstance',recycleMcpUiInstance:'recycleInstance'}[method]??method,(...args)=>agent[method](...args)]))});
  return {genUi,pluginUiBridge,pluginUiSampling:createPluginUiSamplingService({sample:params=>agent.sampleMcpApp(params),cancelSampling:params=>agent.cancelMcpAppSampling(params)}),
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
  invalidateAccount(){accountBindings.invalidate();},
  dispose(){for(const runtime of [...ownedRuntimes])runtime.dispose();accountBindings.invalidate();privatePorts.delete(registry);},
 };
 privatePorts.set(registry,ports);return ports;
}
