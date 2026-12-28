// The original Main/Window Host owns only windows, attachments and extensions.
// Accepted tasks, NativeActors, SQL, scheduler and credentials stay on Natsum's
// already-running canonical owner and are accessed through these private ports.
import {join} from 'node:path';
import {writeFile,unlink,mkdir} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';
import {hostToolEnvironment} from './host-platform.mjs';
export {natsumRevealPath,natsumAboutArtwork} from './host-platform.mjs';
import {natsumElectronOwnerFromEnvironment} from './owner-transport.mjs';
import {createElectronPrivateSettingProxy} from './private-setting-ports.mjs';
import {createElectronPrivateRepository} from './private-repository-ports.mjs';
import {createNatsumElectronHostRegistry} from './host-registry.mjs';
import {createNatsumServiceBridge} from '../natsum-core/src/upstream-window-controller.mjs';
import {DatabaseStartupCoordinator,resolveStartupWindowBootstrap,HostResponseTypes} from './dist/upstream-host.mjs';
export {createNatsumOriginalSourceRequire} from './dependency-resolution.mjs';
export {createNatsumUpdates} from './update-controller.mjs';
export {updateLabels as natsumUpdateLabels} from './update-copy.mjs';
let transport,mainBridge,accountRevision=-1;
const owners=new WeakMap();
const hosted=new Set(),windowHosts=new Set();
const readyHosts=new Set();
export const NATSUM_ELECTRON_MAIN_OWNER=Symbol.for('natsum.electron.private-owner');
export const NATSUM_ELECTRON_ACCOUNT_READY=Symbol.for('natsum.electron.account-ready');
function owner(){return transport??=globalThis[NATSUM_ELECTRON_MAIN_OWNER]??natsumElectronOwnerFromEnvironment();}
const privateRequest=(method,args)=>owner().requestPrivate(method,args);
export const createNatsumOriginalSettingService=()=>createElectronPrivateSettingProxy(privateRequest);
export function createNatsumOriginalCredentialService(){
 mainBridge??=createNatsumServiceBridge({request:owner().request});
 return mainBridge.service('credential');
}
export const createNatsumOriginalRepository=name=>createElectronPrivateRepository(privateRequest,name);
export function createNatsumOriginalLocalServices(options,integration){
 const runtime=createNatsumElectronHostRegistry({owner:owner(),...integration,
  navigation:options.appControlNavigation,resolveSource:options.resolveAppControlDiscoverySource,
  registerSandbox:options.registerPluginSandbox,browserControlExecutor:options.browserControlExecutor,
  cuaOperationStateReporter:options.cuaOperationStateReporter,onCuaPipSessionLifecycle:options.onCuaPipSessionLifecycle});
 owners.set(runtime.collection,runtime);
 hosted.add(runtime);
 options.onAppControlServiceCreated?.(runtime.host.appControl);
 return runtime.collection;
}
export function getNatsumOriginalUserOptionsReader(collection){
 const runtime=owners.get(collection);if(!runtime)throw Error('Original Natsum Window Host registry is unavailable');
 return runtime.host.userOptionsReader;
}
export function getNatsumOriginalWindowExtensions(collection){
 const runtime=owners.get(collection);if(!runtime)throw Error('Original Natsum Window Host registry is unavailable');
 const extensions=runtime.runtime;
 return {service:extensions.services.extensions,viewsService:extensions.services.extensionViews,grantsService:extensions.services.extensionGrants,
  receiveControl:extensions.receiveControl,announceReady:extensions.announceReady,refreshInventory:extensions.refreshInventory,dispose:extensions.dispose};
}
export function disposeNatsumOriginalServices(collection){const runtime=owners.get(collection);runtime?.dispose();hosted.delete(runtime);owners.delete(collection);}
export async function disposeNatsumOriginalServicesAndWait(collection){const runtime=owners.get(collection);await runtime?.disposeAndWait();hosted.delete(runtime);owners.delete(collection);}
export function createNatsumHostDatabaseStartup(options){
 let disposed=false;
 const coordinator=new DatabaseStartupCoordinator({startupId:options.startupId,publish:options.publish,
  prepare:async report=>{
   try{
    report('preparing_host_storage','checking');await owner().verify();
    if(disposed)throw Error('Original Window Host startup cancelled');
    // verify() is answered by the same canonical Node worker that prepared its
    // actual stores. Do not run the original separate SQLite preparation workers.
    report('starting_services');await options.initializeServices();
   }catch(error){options.onFailure(error);throw error;}
  }});
 return {coordinator,dispose(){disposed=true;}};
}
export async function natsumStartupWindowBootstrap(options){
 const current=owner(),settings=await createNatsumOriginalSettingService().get();
 const projection=Object.fromEntries(['lastActiveWorkspace','lastWorkspaceSession','lastActiveTabIndex'].filter(key=>settings[key]!==undefined).map(key=>[key,settings[key]]));
 const directory=join(current.context.profile,'electron-bootstrap');await mkdir(directory,{recursive:true,mode:0o700});
 const file=join(directory,randomUUID()+'.json');
 // Immutable, short-lived metadata input to the original bootstrap factory;
 // it is neither a settings writer nor a second accepted workspace registry.
 await writeFile(file,JSON.stringify(projection)+'\n',{flag:'wx',mode:0o600});
 try{return await resolveStartupWindowBootstrap({...options,settingsFile:file,conversationWorkspaceDir:current.context.workspace});}
 finally{await unlink(file);}
}
export function natsumRendererUrl(page,query={}){
 if(page!=='index')throw Object.assign(Error('The original cloud login window is not configured; use the Natsum account dialog'),{code:'natsum_original_cloud_login_unavailable'});
 const url=new URL('/assets/electron/natsum.html',owner().context.origin);
 for(const [key,value]of Object.entries(query))url.searchParams.set(key,String(value));
 return url.href;
}
export function isNatsumRendererUrl(value){
 try{const url=new URL(value);return url.origin===owner().context.origin&&url.pathname==='/assets/electron/natsum.html'&&!url.username&&!url.password;}catch{return false;}
}
export const natsumWindowHostEnvironment=()=>({...hostToolEnvironment(process.env),...owner().childEnvironment()});
export async function natsumAwaitHostAccountReady(){await globalThis[NATSUM_ELECTRON_ACCOUNT_READY];}
export function trackNatsumWindowHostAccount(host){
 windowHosts.add(host);host.once('exit',()=>{windowHosts.delete(host);readyHosts.delete(host);});
 host.on('message',message=>{if(message?.type===HostResponseTypes.DatabaseStartupState&&message.state?.phase==='ready')readyHosts.add(host);});
 return host;
}
export const natsumOriginalRuntimeTopology=()=>({windowHosts:[...windowHosts],readyHosts:readyHosts.size});
export function updateNatsumMainAccountCookie(cookie,revision){
 owner().bindAccountCookie(cookie);
 for(const host of windowHosts)host.postMessage({type:'natsum-electron/account-context',cookie,revision});
}
export function acceptNatsumAccountContextMessage(message){
 if(message?.type!=='natsum-electron/account-context')return false;
 if(!Number.isSafeInteger(message.revision)||message.revision<0)throw Error('Invalid private account revision');
 if(message.revision<=accountRevision)return true;
 owner().bindAccountCookie(message.cookie);accountRevision=message.revision;
 for(const runtime of hosted)runtime.invalidateAccount();
 return true;
}
export function natsumHostProcessEnvironment(){
 const runtime=Object.fromEntries(Object.entries(process.env).filter(([key])=>/^(GLOOM_.+|NATSUM_ELECTRON_.+)$/.test(key)&&!/(TOKEN|KEY|SECRET|PASSWORD|AUTHORIZATION)/i.test(key)));
 return {...runtime,...hostToolEnvironment(process.env)};
}
export function natsumCaptureLoginShellEnvironment(original,options){
 return process.env.NATSUM_ELECTRON_OWNER_FIXTURE?Promise.resolve(null):original(options);
}
export function assertNatsumDataBaseDir(value){
 if(value!==owner().context.profile)throw Object.assign(Error('Changing the canonical Natsum data root requires its storage migration owner'),{code:'natsum_data_root_migration_required'});
}
export function natsumFixtureVisibility(original){if(!process.env.NATSUM_ELECTRON_OWNER_FIXTURE)return original();}
export function natsumFixtureWindowOptions(options){return process.env.NATSUM_ELECTRON_OWNER_FIXTURE?{...options,show:false}:options;}
export function createUnconfiguredOriginalClientConfigFetcher(){
 return async()=>{throw Object.assign(Error('Original cloud rollout owner is not configured for Natsum'),{code:'original_cloud_owner_missing'});};
}
export function natsumRemoteReleaseRoots(){
 const value=process.env.NATSUM_SOURCE_RELEASE_ROOT;
 if(!value)return [];
 const url=new URL(value);if(url.origin!=='https://ai.iphone5.cn'||url.username||url.password||url.search||url.hash)throw Error('Source release artifacts must use the verified DeekSuck origin');
 return [url.href.replace(/\/$/,'')];
}
export function natsumPreinstalledReleaseRoots(){
 const value=process.env.NATSUM_PREINSTALLED_TOOLS_RELEASE_ROOT;
 if(!value)return [];
 const url=new URL(value);if(url.origin!=='https://ai.iphone5.cn'||url.username||url.password||url.search||url.hash)throw Error('Preinstalled resource artifacts must use the verified DeekSuck origin');
 return [url.href.replace(/\/$/,'')];
}
