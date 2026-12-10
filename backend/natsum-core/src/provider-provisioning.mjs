// Preserve the original source, target transaction/CAS/rollback, executor and
// Main lane coordinator. This module only binds their existing owner ports.
import {join} from 'node:path';
import {getNatsumProviderHostPorts} from './providers.mjs';
import {createProviderProvisioningSource,createProviderProvisioningTarget,listProviderProvisioningCredentialKeys,
 createRemoteProviderProvisioningExecutor,ProviderProvisioningEnvironmentCoordinator,ProviderProvisioningExecutionError,
 createHostProviderProvisioningStatus,HostMessageTypes,buildRemoteEnvironmentKey} from './upstream-provisioning.mjs';

const release=value=>typeof value==='function'?value():value?.dispose();
export function createNatsumProviderProvisioning({profile,providerServices,hostPorts,onError=()=>{}}){
 const provider=getNatsumProviderHostPorts(providerServices);
 if(!provider||!hostPorts?.settingService||!hostPorts?.credentialTransactionService||!hostPorts?.credentialCipherProvider||!hostPorts?.credentialFilePath)throw Error('Provider Provisioning requires the existing same-owner runtime, settings and credential ports');
 const source=createProviderProvisioningSource({personalRepository:provider.personalRepository,settingService:hostPorts.settingService,
  credentialFilePath:hostPorts.credentialFilePath,personalConfigFilePath:provider.personalConfigFilePath,cipherProvider:hostPorts.credentialCipherProvider});
 const target=createProviderProvisioningTarget({providerRuntime:provider.runtime,personalRepository:provider.personalRepository,
  accountProviderSource:provider.accountProviderSource,credentialService:hostPorts.credentialTransactionService,settingService:hostPorts.settingService,
  personalConfigFilePath:provider.personalConfigFilePath,stateFilePath:join(profile,'runtime/provider/provisioning.json'),
  listProvisioningCredentialKeys:()=>listProviderProvisioningCredentialKeys(hostPorts.credentialFilePath)});
 const coordinator=new ProviderProvisioningEnvironmentCoordinator(),registrations=new Map(),disposers=[];let disposed=false;
 const status=createHostProviderProvisioningStatus(message=>{
  const operation=message.action==='retry'?coordinator.retry(message.sourceServerId):coordinator.getLaneStatus(message.sourceServerId,{waitForIdle:message.action==='wait'});
  void operation.then(value=>status.handleResult({type:HostMessageTypes.ProviderProvisioningLaneResult,requestId:message.requestId,status:value}));
 });
 function sourceChanged(trigger){return disposed?Promise.resolve():coordinator.requestAll(trigger);}
 disposers.push(provider.runtime.configService.onDidChange(reason=>{if(reason==='personal:updated')void sourceChanged('personal-config').catch(onError);}));
 if(typeof hostPorts.settingService.onDidUpdate==='function')disposers.push(hostPorts.settingService.onDidUpdate(event=>{
  if(event.keys.some(key=>['providerFamilyDomain','providerFamilyConnectionSelections'].includes(key)))void sourceChanged('account-settings').catch(onError);
 }));
 function register(environmentKey,registrationId,connection,sourceServerId,assertCurrent){
  const executor=createRemoteProviderProvisioningExecutor({source,target:connection.services?.providerProvisioningTargetService});
  const registration=coordinator.register(environmentKey,registrationId,async()=>{
   assertCurrent();const result=await executor.syncLocalToRemote();assertCurrent();
   if(!['applied','already-applied'].includes(result.status))throw new ProviderProvisioningExecutionError(result.errorMessage??'Provider Provisioning failed',result.errorCode??'target-apply-failed');
  },sourceServerId);
  registration.initialSync.catch(onError);return registration;
 }
 function bindConnections(sourceServer){
  let stopped=false,queue=Promise.resolve();
  const reconcile=()=>{
   queue=queue.then(async()=>{
    if(disposed||stopped)return;
    const desired=new Map(),snapshot=await sourceServer.directory.snapshot();
    if(disposed||stopped)return;
    for(const state of sourceServer.manager.listStates()){
     if(state.state!=='online'||!state.sourceServerId)continue;
     const connection=sourceServer.manager.getOnlineConnection(state.sourceServerId),profile=snapshot.profiles.find(row=>row.profileId===state.profileId);
     if(!connection||!profile)continue;
     desired.set('managed:'+state.profileId,{connection,sourceServerId:state.sourceServerId,environmentKey:buildRemoteEnvironmentKey(profile.target),
      assertCurrent(){if(sourceServer.manager.getOnlineConnection(state.sourceServerId)!==connection)throw new ProviderProvisioningExecutionError('Source connection changed','session-unavailable');}});
    }
    for(const row of sourceServer.directRegistry.listConnections()){
     if(row.state!=='online'||!row.sourceServerId)continue;
     const connection=sourceServer.directRegistry.getOnlineSource(row.sourceServerId);if(!connection)continue;
     desired.set('direct:'+row.sourceServerId,{connection,sourceServerId:row.sourceServerId,environmentKey:buildRemoteEnvironmentKey(row.target),
      assertCurrent(){if(sourceServer.directRegistry.getOnlineSource(row.sourceServerId)!==connection)throw new ProviderProvisioningExecutionError('Source connection changed','session-unavailable');}});
    }
    for(const [id,entry] of registrations)if(!desired.has(id)||desired.get(id).connection!==entry.connection){entry.registration.dispose();registrations.delete(id);}
    for(const [id,entry] of desired)if(!registrations.has(id))registrations.set(id,{...entry,registration:register(entry.environmentKey,id,entry.connection,entry.sourceServerId,entry.assertCurrent)});
   }).catch(onError);return queue;
  };
  const listeners=[sourceServer.manager.onDidChangeState(reconcile),sourceServer.onDidChangeDirectConnections(reconcile)];
  void reconcile();const dispose=()=>{if(stopped)return;stopped=true;listeners.forEach(release);for(const entry of registrations.values())entry.registration.dispose();registrations.clear();};
  disposers.push(dispose);return dispose;
 }
 return {services:{providerProvisioningStatus:status.service},source,target,coordinator,sourceChanged,bindConnections,
  dispose(){if(disposed)return;disposed=true;disposers.splice(0).forEach(release);for(const entry of registrations.values())entry.registration.dispose();registrations.clear();}};
}
