// Reuse the original directory, transport/connection lifecycle and IChannel
// owners. No network connection or package download is made during assembly.
import {randomUUID} from 'node:crypto';
import {join} from 'node:path';
import {SourceServerDirectory,SourceServerConnectionManager,createSourceServerManagementService,
 createRemoteProjectService,createRemoteProjectConnectionAdmission,releaseRemoteProjectProfileHost,
 findRemoteProjectHostIdForProfile,remoteProjectHostIdForTarget,remoteProjectHostIdForProfile,
 prepareRemoteServerConnection,updateRemoteProjectHostServer,createWindowProjectChangesService,
 createWindowRemoteConnectionRegistry,connectServerRemote,resolveSourceServerReleaseAsset,
 parseRemoteWorkspaceIdentity,buildServerRemoteWorkspaceIdentity,buildRemoteHostWorkspaceIdentity,remoteHostIdFromWorkspaceIdentity,
 createHttpServer,serviceDescriptors,setDataBaseDir,bindRemoteProjectIdentities,Emitter} from './upstream-source-server.mjs';

export function createNatsumSourceServerServices({profile,database,projectService,settingService,credentialService,broadcastService,
 onProjectChange=()=>broadcastService.send({channel:'state:projects',payload:{}}),onError=()=>{},
 remoteAssets={},createAdapter,connectServer,fetchImpl=fetch}){
 setDataBaseDir(profile);
 // Absence means no artifact source, rather than the original Gloom CDN.
 const assets={...remoteAssets,remoteCacheDir:join(profile,'source-server-cache'),
  remoteCdnBaseUrls:remoteAssets.remoteCdnBaseUrls??[],remoteCdnBaseUrl:remoteAssets.remoteCdnBaseUrl??''};
 const assetFetch=async(input,options)=>{
  const url=new URL(typeof input==='string'?input:input instanceof URL?input.href:input.url);
  if(url.origin!=='https://ai.iphone5.cn'||url.username||url.password)throw Object.assign(Error('Source Server artifacts require a verified local archive or DeekSuck origin'),{code:'natsum_source_artifact_origin'});
  // Check every redirect independently; a descriptor cannot escape the origin.
  const response=await fetchImpl(input,{...options,redirect:'manual'});
  if(response.status>=300&&response.status<400)throw Object.assign(Error('Source Server artifact redirect is not configured'),{code:'natsum_source_artifact_redirect'});
  return response;
 };
 const resolveRelease=async(probe,target,options)=>{
  const release=await resolveSourceServerReleaseAsset(probe,assets,target,{fetch:assetFetch},options);
  for(const url of release.urls){
   let candidate;try{candidate=new URL(url);}catch{if(release.localArchivePath)continue;throw Error('Source Server archive URL is not absolute');}
   if(candidate.origin!=='https://ai.iphone5.cn'||candidate.username||candidate.password)throw Object.assign(Error('Source Server archive must use the verified DeekSuck origin'),{code:'natsum_source_artifact_origin'});
  }
  return release;
 };
 let remoteProject,management;
 // An empty directory has nothing to migrate. Avoid advancing a fresh
 // workspace's revision when its first read constructs the original UI.
 const directorySettings={
  get:async(...args)=>{
   const settings=await settingService.get(...args);
   if(settings.sourceServerDirectoryMigrationVersion===undefined&&
      !settings.lastWorkspaceSession?.some(entry=>entry.kind==='remote'&&entry.target?.kind!=='server')&&
      !settings.connectionProfiles?.length&&!settings.sourceServers?.length&&!settings.sourceServerWorkspaceHistory?.length)
    return {...settings,sourceServerDirectoryMigrationVersion:1};
   return settings;
  },
  update:(...args)=>settingService.update(...args),
 };
 const directory=new SourceServerDirectory({settingService:directorySettings,credentialService});
 const manager=new SourceServerConnectionManager({directory,
  admitConnection:input=>createRemoteProjectConnectionAdmission(remoteProject)(input),
  onProjectChange,resolveRelease,...(createAdapter?{createAdapter}:{}),...(connectServer?{connectServer}:{}),
  logWarn:(_message,error)=>onError(error)});
 const directChanges=new Emitter();
 const directRegistry=createWindowRemoteConnectionRegistry({createId:randomUUID,onConnectionChanged:()=>{onProjectChange();directChanges.fire(directRegistry.listConnections());},
  resolveSourceServerId:handle=>handle.serverInfo.serverId,
  connect:async request=>{
   if(request.target.kind!=='server')throw Object.assign(Error('SSH/WSL/Docker connections are owned by SourceServerConnectionManager'),{code:'source_server_route_required'});
   const admission=await prepareRemoteServerConnection({service:remoteProject,credentials:credentialService,target:request.target,intent:request.membershipIntent??'retain'});
   // This is the existing source-server WS/host-capability transport, not a
   // newly invented remote command protocol.
   const closed=new Emitter();
   const connection=await connectServerRemote(admission.target,{signal:request.signal,commitMembership:admission.commit,fetchImpl,
    onClose:event=>closed.fire({exitCode:event.code,signal:null,error:event.reason})});
   return {...connection,serverInfo:connection.serverInfo,onDidClose:closed.event,dispose(){connection.dispose();closed.dispose();}};
  }});
 remoteProject=createRemoteProjectService({database,controller:true,afterChange:onProjectChange,
  connectHost:async host=>{
   if(host.target?.kind==='server'){
    const connected=await directRegistry.connectSource({target:host.target,remoteAssets:assets,membershipIntent:'retain'});
    return remoteProjectHostIdForTarget(host.target,connected.sourceServerId);
   }
   const snapshot=await management.getSnapshot();
   const choices=snapshot.profiles.filter(row=>row.lifecycleState!=='retired'&&findRemoteProjectHostIdForProfile(row)===host.id);
   const preferred=new Set(snapshot.servers.map(row=>row.preferredProfileId));
   const selected=choices.find(row=>preferred.has(row.profileId))??choices[0];
   if(!selected)throw Error('remote-project.profile-not-found');
   const connected=await management.connectProfile(selected.profileId,{retainedOnly:true});
   const row=connected.profiles.find(row=>row.profileId===selected.profileId);
   if(!row||!connected.states.some(state=>state.profileId===row.profileId&&state.state==='online'))throw Error('project.host-offline');
   return remoteProjectHostIdForProfile(row);
  },
  updateHost:(host,input)=>updateRemoteProjectHostServer(management,host,input),
  readConnectionStates:async()=>{
   const result=new Map();
   for(const row of directRegistry.listConnections())if(row.target.kind==='server')result.set(remoteProjectHostIdForTarget(row.target,row.sourceServerId),{connectionStatus:row.state==='online'?'online':row.state==='connecting'?'connecting':'offline'});
   const snapshot=await directory.snapshot();
   for(const state of manager.listStates()){
    const row=snapshot.profiles.find(row=>row.profileId===state.profileId);if(!row)continue;
    const id=findRemoteProjectHostIdForProfile(row);if(!id)continue;
    const status=state.state==='online'?'online':['bootstrapping','retrying','updating'].includes(state.state)?'connecting':'offline';
    if(result.get(id)?.connectionStatus==='online')continue;
    result.set(id,{connectionStatus:status,lastConnectionError:state.error,lastConnectionStatus:state.state,upgradeTarget:state.upgradeTarget,errorCode:state.errorCode,
     ...(state.upgradeTarget==='server'?{canUpdateServer:true}:{})});
   }
   return result;
  }});
 management=createSourceServerManagementService({directory,manager,resolveRelease,
  onBeforeSourceServerRemoved:async id=>{
   const host=remoteHostIdFromWorkspaceIdentity(buildServerRemoteWorkspaceIdentity({serverId:id,workspacePath:'/'}));
   if(!host)throw Error('remote-project.invalid-host-identity');
   await remoteProject.removeHost(host);
  },
  releaseUnboundProfileHost:(profile,profiles)=>releaseRemoteProjectProfileHost(remoteProject,profile,profiles)});
 const changes=createWindowProjectChangesService(broadcastService);
 return {services:{remoteProject,sourceServerManagement:management,windowProjectChanges:changes},directory,manager,directRegistry,
  onDidChangeDirectConnections:directChanges.event,
  windowProjectDirectory:{projectService,remoteProjectService:remoteProject,changesService:changes},
  resolveScope(identity){
   const target=parseRemoteWorkspaceIdentity(identity);if(!target?.sourceServerId)throw Error('remote-project.invalid-workspace-identity');
   const connection=manager.getOnlineConnection(target.sourceServerId)??directRegistry.getOnlineSource(target.sourceServerId);
   if(!connection)throw Error('project.host-offline');
   return {services:connection.services??connection.handle?.services,target};
  },
  resolveControllerSource(scope){
   const target=parseRemoteWorkspaceIdentity(scope?.workspaceIdentity);
   if(!target?.sourceServerId||target.workspacePath!==scope.workspacePath)return null;
   const connection=manager.getOnlineConnection(target.sourceServerId)??directRegistry.getOnlineSource(target.sourceServerId);
   const services=connection?.services??connection?.handle?.services;
   return {scope:{kind:'remote',sourceServerId:target.sourceServerId,workspacePath:target.workspacePath,workspaceIdentity:scope.workspaceIdentity},
    ...(services?{taskService:services.gloomTaskService,agentService:services.gloomAgentService}:{}),sourceAvailability:services?'online':'offline'};
  },
  async resolveProjectHost(hostId){
   const scope=buildRemoteHostWorkspaceIdentity(hostId,'/');
   const parsed=parseRemoteWorkspaceIdentity(scope);
   if(remoteHostIdFromWorkspaceIdentity(scope)!==hostId)throw Error('remote-project.invalid-host-identity');
   const connection=manager.getOnlineConnection(parsed.sourceServerId)??directRegistry.getOnlineSource(parsed.sourceServerId);
   const services=connection?.services??connection?.handle?.services;
   if(!services?.projectService)throw Error('project.host-offline');
   return bindRemoteProjectIdentities(services.projectService,async workspacePath=>{
    await services.sourceServerWorkspaceService.resolveWorkspace({workspacePath});
    return buildServerRemoteWorkspaceIdentity({serverId:parsed.sourceServerId,workspacePath});
   });
  },
  async resolveAppControlSource(hostId){
   const identity=buildRemoteHostWorkspaceIdentity(hostId,'/'),target=parseRemoteWorkspaceIdentity(identity);
   if(remoteHostIdFromWorkspaceIdentity(identity)!==hostId)throw Error('remote-project.invalid-host-identity');
   const current=()=>manager.getOnlineConnection(target.sourceServerId)??directRegistry.getOnlineSource(target.sourceServerId);
   const connection=current();if(!connection)throw Error('project.host-offline');
   const projects=await this.resolveProjectHost(hostId);
   const assertCurrent=()=>{if(current()!==connection)throw Object.assign(Error('Source connection generation changed'),{code:'source_connection_changed'});};
   assertCurrent();return {projects,assertCurrent};
  },
  async dispose(){management.dispose();manager.dispose();await directRegistry.dispose();directChanges.dispose();},
 };
}

// Actual original HTTP/WS/IChannel server. The registry and native proxies are
// supplied by their existing Natsum owners; no alternative service graph starts.
export function createNatsumSourceServerApi(registry,{port=0,host='127.0.0.1',authToken,serverId,workspaceIdentityMapper}={}){
 if(typeof authToken!=='string'||authToken.length<32)throw Error('Source Server requires its private ingress token');
 if(typeof serverId!=='string'||!serverId)throw Error('Persistent Source Server identity required');
 const names={file:'IFileService',mediaPreview:'IMediaPreviewService',git:'IGitService',gitCheckpoint:'IGitCheckpointService',system:'ISystemService',terminal:'ITerminalService',setting:'ISettingService',credential:'ICredentialService',broadcast:'IBroadcastService',tasks:'IGloomTaskService',agent:'IGloomAgentService',session:'IGloomSessionService',project:'IProjectService',managedWorktree:'IManagedWorktreeService',managedWorktreeInventory:'IManagedWorktreeInventoryService',remoteProject:'IRemoteProjectService',taskGroup:'ITaskGroupService',providerSettings:'IProviderSettingsService',providerProvisioningTarget:'IProviderProvisioningTargetService',sourceServerWorkspace:'ISourceServerWorkspaceService',sourceServerManagement:'ISourceServerManagementService',windowProjectChanges:'IWindowProjectChangesService',skills:'ISkillsService',commands:'ICommandsService',hooks:'IHooksService',memory:'IMemoryService',outputStyle:'IOutputStyleService',subagents:'ISubagentsService'};
 // Original source-settings attachment channels. The desktop-only policy is
 // applied per physical connection in packages/server/src/http.ts.
 Object.assign(names,{
  skillSync:'ISkillSyncService',mcpSync:'IMcpSyncService',pluginSync:'IPluginSyncService',
  userConfigSync:'IUserConfigSyncService',settingsSync:'ISettingsSyncService',
  pluginManagement:'IPluginManagementService',
 });
 const collection=new serviceDescriptors.ServiceCollection();
 for(const [key,descriptor] of Object.entries(names))if(registry[key])collection.register(serviceDescriptors[descriptor],registry[key]);
 return createHttpServer(collection,port,{host,authToken,authRequired:true,serverId,virtualProjects:true,
  ...(workspaceIdentityMapper?{workspaceIdentityMapper}:{})});
}
