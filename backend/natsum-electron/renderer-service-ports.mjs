// Only Electron's original Main can transfer these real attachment ports.
// Admission, RemoteServiceAccess, scoped registration and readiness ACK all use
// the original factories. Existing Natsum HTTP chat/run owners stay unchanged.
import {createMessagePortServiceConnection} from '../../frontend/gloom-app/packages/client/src/messageport.ts';
import {ProxyChannel,getDelayedChannel} from '../../frontend/gloom-app/packages/rpc/src/index.ts';
import {InternalChannels,databaseStartupStateSchema} from '../../frontend/gloom-app/packages/shared/src/index.ts';
import {DatabaseStartupAdmission} from '../../frontend/gloom-app/packages/desktop/src/renderer/src/databaseStartupAdmission.ts';
import {handleSourceSettingsServicePortMessage} from '../../frontend/gloom-app/packages/desktop/src/renderer/src/sourceSettingsServicePortBridge.ts';
import {parseRemoteWorkspaceServicePortMessage,parseRemoteWorkspaceServicePortReleasedMessage,notifyRemoteWorkspaceServicePortReady} from '../../frontend/gloom-app/packages/desktop/src/renderer/src/remoteWorkspaceServicePortBridge.ts';
import {buildRemoteWorkspaceSessionServicesForRegistration} from '../../frontend/gloom-app/packages/desktop/src/renderer/src/remoteWorkspaceSessionServices.ts';
import {registerBaseWorkspaceServices,registerRemoteWorkspaceSession,unregisterRemoteWorkspaceSession,getRemoteWorkspaceSession,createRemoteWorkspaceDisconnectedError} from '../../frontend/gloom-app/packages/ui/src/index.ts';
import {bindPluginUiDelivery} from './plugin-ui-delivery.mjs';

const electron=typeof window!=='undefined'&&'gloom' in window;
const admission=new DatabaseStartupAdmission(),pending=[],attachments=new WeakMap();
let connection,base,resolveReady,rejectReady;
const ready=electron?new Promise((resolve,reject)=>{resolveReady=resolve;rejectReady=reject;}):Promise.resolve(null);
// Keep early initialization failures observed until connectRuntime consumes it.
void ready.catch(()=>{});
function remote(params){
 if(!base){pending.push(params);return;}
 const peer=createMessagePortServiceConnection(params.port);
 const services=buildRemoteWorkspaceSessionServicesForRegistration({baseServices:base,remoteServices:peer.services,targetKind:params.target.kind,sourceServerId:params.sourceServerId});
 const session={sessionId:params.sessionId,...Object.fromEntries(['sourceServerId','workspacePath','workspaceIdentity','workspacePurpose'].filter(key=>params[key]!==undefined).map(key=>[key,params[key]])),
  target:params.target,services,dispose:reason=>peer.dispose(reason??createRemoteWorkspaceDisconnectedError())};
 attachments.set(session,params.attachmentId);registerRemoteWorkspaceSession(session);notifyRemoteWorkspaceServicePortReady(params);
}
function enter(){
 if(connection)return;
 const port=admission.takeReadyPort();if(!port)return;
 connection=createMessagePortServiceConnection(port,{sourceServerManagementService:true,deviceSyncStateService:true,extensionsService:true,managedWorktreeService:true,managedWorktreeInventoryService:true});
 resolveReady(connection);
}
function receive(event){
 if(event.source!==window)return;
 if(handleSourceSettingsServicePortMessage(event))return;
 const scoped=parseRemoteWorkspaceServicePortMessage(event);if(scoped){remote(scoped);return;}
 const released=parseRemoteWorkspaceServicePortReleasedMessage(event);
 if(released){const session=getRemoteWorkspaceSession(released.sessionId);if(session&&attachments.get(session)===released.attachmentId)unregisterRemoteWorkspaceSession(released.sessionId);return;}
 if(event.data?.type===InternalChannels.DatabaseStartupState){
  const result=databaseStartupStateSchema.safeParse(event.data.state);if(!result.success)return;
  if(!admission.acceptState(result.data))return;
  if(result.data.phase==='failed')rejectReady(Object.assign(Error('Original Window Host startup failed'),{code:result.data.errorCode}));
  enter();return;
 }
 if(event.data?.type===InternalChannels.ServicePort&&event.ports[0]){
  admission.acceptPort({databaseStartupId:event.data.databaseStartupId},event.ports[0]);enter();
 }
}
if(electron){
 window.addEventListener('message',receive);
 // Match the original desktop renderer. Reloading reuses the live Host:
 // Main transfers a fresh port but only replays its ready state on request.
 window.postMessage({type:InternalChannels.DatabaseStartupControl,control:{action:'snapshot'}},'*');
 window.addEventListener('beforeunload',()=>{window.removeEventListener('message',receive);connection?.dispose();},{once:true});
}


export function withOriginalElectronHostServices(original){
 if(!electron)return original;
 const slots=new Set(['extensionsService','extensionViewsService','extensionGrantsService','genUiService','pluginUiBridgeService','pluginUiSamplingService','pluginUiAppToolsService']);
 // Device transfer uses the native Host's private connection. A browser
 // window and Pocket cannot acquire these authenticated service ports.
 for(const service of ['skillSyncService','mcpSyncService','pluginSyncService','userConfigSyncService','settingsSyncService'])slots.add(service);
 // List devices on the very same Host that grants source-settings attachments.
 slots.add('sourceServerManagementService');
 slots.add('deviceSyncStateService');
 const delayed=new Map();
 const combined=new Proxy(original,{get(target,key,receiver){
  if(!slots.has(key))return Reflect.get(target,key,receiver);
  if(!delayed.has(key)){
   const service=ProxyChannel.toService(getDelayedChannel(ready.then(peer=>{
   const value=peer.services[key];if(!value)throw Error('Original Electron Host did not expose '+String(key));
   // fromService exposes IServerChannel(context, name, payload), whereas
   // getDelayedChannel uses IChannel(name, payload). The attached MessagePort
   // already owns the peer context. Keep dynamic event arguments and method
   // parameters in their original positions when the port becomes ready.
   const channel=ProxyChannel.fromService(value);
   return {call:channel.call.bind(channel,undefined),listen:channel.listen.bind(channel,undefined)};
   })));
   delayed.set(key,key==='pluginUiBridgeService'?bindPluginUiDelivery(service,original.gloomAgentService):service);
  }
  return delayed.get(key);
 }});
 base=combined;registerBaseWorkspaceServices(combined);for(const params of pending.splice(0))remote(params);
 return combined;
}
