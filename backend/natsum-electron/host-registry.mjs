// Original Window Host factories over the canonical Natsum service owners.
// Main supplies its real MessagePort/Sandbox and its original Controller rows.
// No Agent, database, remote connection, scheduler or sandbox is recreated here.
import {createNatsumElectronServiceRegistry,getNatsumElectronRegistryPorts} from './service-registry.mjs';
import {createNatsumElectronHostPorts} from './host-ports.mjs';
import {createElectronPrivateSettingProxy} from './private-setting-ports.mjs';
import {collectBrowserAmbientContext,selectGenUiModelContext,serviceDescriptors} from './dist/upstream-host.mjs';
import {createNatsumServiceBridge} from '../natsum-core/src/upstream-window-controller.mjs';
import {attachNatsumBrowserExecutor} from './host-browser-executor.mjs';

export function createNatsumElectronHostRegistry({owner,executor,taskRows,postToMain,registerSandbox,navigation,resolveSource,browserControlExecutor,cuaOperationStateReporter,onCuaPipSessionLifecycle,onError=console.error}){
 if(typeof owner?.request!=='function'||typeof owner?.requestPrivate!=='function')throw Error('Verified Natsum owner transport required');
 const requestPrivate=(method,args,signal)=>owner.requestPrivate(method,args,signal);
 // The original Gloom plugin catalog/config is owned by the real ZCode
 // management runtime. It is separate from the currently selected chat kernel.
 const pluginBridge=createNatsumServiceBridge({request:owner.request,workspacePath:()=>owner.context.workspace,executor:()=> 'zcode',onError});
 const collection=createNatsumElectronServiceRegistry({request:owner.request,workspace:owner.context.workspace,executor,onError,
  overrides:{pluginManagement:pluginBridge.service('pluginManagement')}});
 const ports=getNatsumElectronRegistryPorts(collection),services=ports.services;
 const settings=createElectronPrivateSettingProxy(requestPrivate);
 // Preserve all remaining original methods through the original channel. A
 // missing backend owner reports its real integration error, never success.
 const settingService=new Proxy(services.settings,{get(target,key){return key in settings?settings[key]:Reflect.get(target,key);}});
 services.settings=settingService;collection.register(serviceDescriptors.ISettingService,settingService);
 const accountChanged=new Set();
 const models={getView:input=>requestPrivate('modelSelection.getView',input===undefined?[]:[input]),
  onDidChange(listener){
   let disposed=false,revision=0,last;
   const changed=async()=>{
    const current=++revision;
    try{const view=await models.getView();if(disposed||current!==revision)return;
     const key=JSON.stringify(view);if(key!==last){last=key;listener(view);}
    }catch(error){if(!disposed)onError(error);}
   };
   // Both producers belong to the canonical backend. No synthetic timer or
   // empty model catalog is used as a substitute for their actual events.
   accountChanged.add(changed);
   const provider=services.providerSettings.onDidChange(()=>void changed());
   const broadcast=services.broadcast.onMessage(message=>{if(['state:settings','state:models'].includes(message?.channel))void changed();});
   return {dispose(){disposed=true;accountChanged.delete(changed);provider.dispose();broadcast.dispose();}};
  }};
 services.modelSelection=models;collection.register(serviceDescriptors.IModelSelectionService,models);
 const host=createNatsumElectronHostPorts({registry:services,agent:services.agent,models,
  workspace:owner.context.workspace,profile:owner.context.profile,requestPrivate,resolveSource,navigation,taskRows,
  readAccount:()=>requestPrivate('account.getIdentity',[])});
 const runtime=host.attachMain({postToMain,registerSandbox});
 const hostCallbacks={};
 if(browserControlExecutor)hostCallbacks.ambient=async(params,context)=>{
  if(!context.workspacePath||params.workspacePath!==context.workspacePath||params.clientMode!=='desktop-continuous'||
     !params.sessionId||params.remoteSessionId||params.workspaceIdentity)throw Error('Invalid browser context target');
  context.assertCurrent();
  const [state,widgets]=await Promise.all([
   collectBrowserAmbientContext(browserControlExecutor,params),
   runtime.services.genUi.listState({workspacePath:params.workspacePath,sessionId:params.sessionId})
    .then(selectGenUiModelContext).catch(()=>[]),
  ]);
  context.assertCurrent();
  if(!state&&!widgets.length)return null;
  // Ambient state is a hint. Do not copy credentials, query parameters,
  // document fragments or a list of inactive pages to a model endpoint.
  if(state?.currentUrl){
   const url=new URL(state.currentUrl);
   url.search='';url.hash='';
   state.currentUrl=url.href;
  }
  return {...(state?{browser:state}:{}),...(widgets.length?{widgets}:{})};
 };
 if(typeof navigation?.openSession==='function')hostCallbacks['appControl.openSession']=async(params,context)=>{
  const metadata=params.binding;
  if(!metadata||typeof metadata.connectionId!=='string'||!metadata.connectionId||metadata.sourceServerId!=='local'||!params.session||params.session.sourceServerId!=='local')throw Error('Original local App navigation binding required');
  const binding={connectionId:metadata.connectionId,sourceServerId:metadata.sourceServerId,signal:context.signal,assertCurrent:context.assertCurrent,...(metadata.uiTarget?{uiTarget:metadata.uiTarget}:{})};
  return navigation.openSession({session:params.session,...(params.uiTarget?{uiTarget:params.uiTarget}:{}),binding});
 };
 if(typeof cuaOperationStateReporter?.onStateChanged==='function')hostCallbacks['cuaState.report']=async({event})=>{await cuaOperationStateReporter.onStateChanged(event);return null;};
 if(typeof onCuaPipSessionLifecycle==='function')hostCallbacks['cuaPip.lifecycle']=async({workspace,event})=>{await onCuaPipSessionLifecycle(workspace,event);return null;};
 const browser=browserControlExecutor?attachNatsumBrowserExecutor({owner,workspace:owner.context.workspace,executor:browserControlExecutor,hostCallbacks,onError}):undefined;
 const names={extensions:'IExtensionsService',extensionViews:'IExtensionViewsService',extensionGrants:'IExtensionGrantsService',
  genUi:'IGenUiService',pluginUiBridge:'IPluginUiBridgeService',pluginUiSampling:'IPluginUiSamplingService',pluginUiAppTools:'IPluginUiAppToolsService'};
 for(const [name,descriptor]of Object.entries(names)){services[name]=runtime.services[name];collection.register(serviceDescriptors[descriptor],runtime.services[name]);}
 return {collection,services,host,runtime,browser,
  invalidateAccount(){host.invalidateAccount();void browser?.accountChanged();for(const changed of accountChanged)void changed();},
  dispose(){void browser?.dispose();accountChanged.clear();runtime.dispose();host.dispose();ports.dispose();pluginBridge.dispose();},
  async disposeAndWait(){await browser?.dispose();this.dispose();},
 };
}
