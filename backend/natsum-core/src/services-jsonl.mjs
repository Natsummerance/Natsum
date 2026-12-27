// Thin transport for the original Gloom local business services.
import {dispatchScheduled,runtimeState,localCall,withLocalAccount} from "./local-dispatch.mjs";
import {createServiceEvents} from "./service-events.mjs";
import {createNatsumFileWatcher} from "./file-watcher.mjs";
import {workspaceHookSettings} from './workspace-hooks.mjs'
import {encodeServiceWire,decodeServiceWire} from "./service-wire.mjs";
import {nativePlatformMethods,dispatchNativePlatform} from './platform.mjs';
import {createNatsumProviderServices} from './providers.mjs';
import {createNatsumWindowController} from './window-controller.mjs';
import {createNatsumServiceBridge} from './upstream-window-controller.mjs';
import {createWorktreeRemovalGate,createWorktreeSessionGateBridge,createNatsumWorktreeServices,createNatsumProjectDataPort} from './worktrees.mjs';
import {createOriginalLocalServices,getOriginalLocalHostPorts} from './original-local-services.mjs';
import {createNatsumSourceServerServices} from './source-server.mjs';
import {createNatsumSourceApiOwner} from './source-api-native.mjs';
import {publishSourceOwnerReceipt} from './source-owner-receipt.mjs';
import {callElectronPrivateProject} from '../../natsum-electron/private-project-ports.mjs';
import {callElectronPrivateSetting} from '../../natsum-electron/private-setting-ports.mjs';
import {callElectronPrivateRepository} from '../../natsum-electron/private-repository-ports.mjs';
import {createNatsumHostModelView} from '../../natsum-electron/host-model-view.mjs';
import {createNatsumBotsServices} from './bots.mjs';
import {createNatsumVoiceServices} from './voice.mjs';
import {createNatsumProviderProvisioning} from './provider-provisioning.mjs';
import {createNatsumClientContentServices} from './client-content.mjs';
import {createNatsumFeedbackServices} from './feedback.mjs';
import {createNatsumMediaPreview} from './media-preview.mjs';
import {createNatsumConversationShareServices} from './conversation-share.mjs';
import {validateProjection,buildSessionsIndexFrames,buildConversationFrames,projectTaskSnapshot,projectWorkspaceConfig,buildWorkspaceConfigFrames} from './native-projection.mjs';
import {encodeNativeProtocol,decodeNativeProtocol,validateNativeCommand,validateNativeClientHello,validateNativeImport,validateNativeReconcile,validateWorkspaceTextRequest,validateWorkspaceTextResult} from './upstream-native-protocol.mjs';
import {accountContext,createAutomationAccounts} from './automation-accounts.mjs';
import {createNativeTaskServices} from './native-task-services.mjs';
import {createNativeStoragePolicy} from './native-storage-policy.mjs';
import {createNativeAgentFacadeOwner} from './native-agent-facade.mjs';
import {createLocalTasks,taskMethods} from "./local-tasks.mjs";
import {createInterface} from "node:readline";
import {execFile} from "node:child_process";
import {promisify} from "node:util";
import {mkdir,realpath,lstat,readFile} from "node:fs/promises";
import {resolve,join,relative,isAbsolute,dirname,basename,win32} from "node:path";
import {expandCustomCommandPrompt,createGloomSessionService,createFileService,createMemoryService,createSkillsService,createCommandsService,createPluginManagementService,createProjectService,createFileWatcherService,createGitService,GitCommitMessageGenerator,createGitCheckpointService,createSystemService,createOutputStyleService,createTaskGroupService,createSubagentsService,createTerminalService,createAppControlService,createAppControlDiscoveryDirectory,ProxyChannel,TaskIndexRepo,AutomationRepo,AutomationService,getWorkspaceHash,setDataBaseDir} from "./upstream-services.mjs";
import {resolvePluginContext,mergeSkillContext} from "./plugin-context.mjs";
// Original service loggers use console.log; reserve stdout for JSONL only.
const diagnostic=console.error.bind(console);console.log=diagnostic;console.info=diagnostic;console.debug=diagnostic;
const profile=resolve(process.env.NATSUM_AUX_ROOT),workspace=resolve(process.argv[2]);
await mkdir(profile,{recursive:true,mode:0o700});
// Original user-service factories see only Natsum's owned profile.
process.env.HOME=profile;
const removeSourceOwnerReceipt=await publishSourceOwnerReceipt({profile,workspace});
const accountOwners=await createAutomationAccounts(profile);
const electronHostModels=createNatsumHostModelView(localCall);
runtimeState.authorizeAutomation=(request,account)=>accountOwners.authorize(request,account);
setDataBaseDir(profile);
const tasks=createLocalTasks(workspace);
process.env.NATSUM_PROJECT_MEMORY_ROOT=join(workspace,".natsum/memories/projects");
const repo=new AutomationRepo();
const automation=new AutomationService(repo,async projectId=>({
 ...await services.project.prepareSession({projectId}),projectId,hostId:"local",
}));
// Gloom's cloud login and marketing surfaces stay inert on Natsum: the account
// owner is DeekSuck, and there is no cloud content publication. Answer with the
// same empty shapes the offline web entry uses instead of failing the request.
// 模型设置页经 oauth 服务读取账号可用性/套餐能力（accountAvailability.families）；
// 缺方法时报 "Unsupported local service operation"，连接状态整体降级为未连接。
// 这里给出与离线入口一致的全空投影：无 Deeksuck 登录时 families 为空、不报错。
const emptyAccountAvailability=()=>({loginProvider:null,userId:null,sessionRevision:null,families:[]});
const services={file:createFileService(),memory:createMemoryService(),skills:createSkillsService({isDesktopRuntime:true}),commands:createCommandsService(),hooks:workspaceHookSettings(),
 oauth:{
  restoreCachedSessionState:async()=>({status:"signed-out"}),
  getActiveProvider:async()=>null,
  getProviders:async()=>[],
  getAccountAvailability:async()=>emptyAccountAvailability(),
  getWebsiteSession:async()=>null,
  refreshAccountProfile:async()=>emptyAccountAvailability(),
  restoreCachedSession:async()=>null,
  restoreSession:async()=>null,
  startOAuth:async(provider)=>({provider,authorizeUrl:"",state:""}),
  startOAuthWithPolling:async(provider)=>({provider,authorizeUrl:"",state:""}),
  pollPendingOAuth:async()=>null,
  handleCallback:async()=>null,
  refreshToken:async()=>{},
  logout:async()=>{},
  logoutAll:async()=>{},
  cancelPending:async()=>{},
 },
 // 扩展宿主由 Electron 原生注册表提供。浏览器没有独立的扩展宿主。
};
services.nativeWeb={describe:async()=>{const {describePiWebTools}=await import('../../natsum-mcp/pi-web/server.mjs');return describePiWebTools();}};
const projectIndex=new TaskIndexRepo(undefined,"local");
let sourceServer,sourceApi;
const worktreeRemovalGate=createWorktreeRemovalGate();
services.project=createProjectService({
 repository:()=>projectIndex.getProjectRepository(),
 workspaceDirectory:join(profile,"workspaces"),
 directories:{home:async()=>workspace,read:params=>services.file.readdir(params)},
 resolveHost:hostId=>sourceServer.resolveProjectHost(hostId),
 data:{repository:()=>projectIndex.getProjectDataRepository(),port:createNatsumProjectDataPort({profile,workspace})},
});
// Admit the launch directory once. A removed registration remains removed on restart.
const projectRepository=await projectIndex.getProjectRepository();
const notifyProjectDirectory=()=>getOriginalLocalHostPorts(localExtras).broadcastService.send({channel:'state:projects',payload:{}});
const nativeFacade=createNativeAgentFacadeOwner({workspace,readModelView:()=>electronHostModels.getView(),
 readHostPorts:()=>getOriginalLocalHostPorts(localExtras),readSubagents:()=>services.subagents,
 readBots:()=>botOwner.services.bots,readAppControl:()=>nativeAppControl,
 prepareProjectExecution:projectId=>services.project.prepareSession({projectId}),
 prepareSessionCreation:async target=>{
  const prepared=projectRepository.reserveCreatedTask({task:{...target,taskId:target.sessionId},projectId:target.projectId??null,
   creationCommand:target.creationCommand,additionalDirectories:target.additionalDirectories});
  await notifyProjectDirectory();
  return {sessionId:prepared.taskId,additionalDirectories:prepared.additionalDirectories};
 },
 prepareForkCreation:async target=>{projectRepository.reserveCreatedTask({task:{...target,taskId:target.sessionId},parentTaskId:target.parentSessionId});await notifyProjectDirectory();},
 onSessionChanged:notifyProjectDirectory,
 resolveSessionDirectories:async target=>(await services.project.resolveSessionDirectories({...target,taskId:target.sessionId})).additionalDirectories,
});
services.nativeStoragePolicy=createNativeStoragePolicy({projects:()=>projectIndex.getProjectRepository(),data:()=>projectIndex.getProjectDataRepository()});
const worktreeSessionGate=createWorktreeSessionGateBridge({removalGate:worktreeRemovalGate,repository:async()=>projectRepository});
if(!projectRepository.readTree({includeDeleted:true,includeTasks:false}).projects.some(project=>project.roots.some(root=>root.rootPath===workspace)))
 projectRepository.saveProject({roots:[workspace],reuseExistingRoot:true});
const windowController=createNatsumWindowController({workspace,readProjects:()=>projectRepository.readTree({includeDeleted:true,includeTasks:false}).projects,
 resolveRemoteSource:(scope,account)=>sourceServer?.resolveControllerSource(scope,account)??null});
services.windowController=windowController.service;
services.project=windowController.decorateProject(services.project);
services.nativeProjection={validateProjection,buildSessionsIndexFrames,buildConversationFrames,projectTaskSnapshot,projectWorkspaceConfig,buildWorkspaceConfigFrames};
services.nativeProtocol={encode:encodeNativeProtocol,decode:decodeNativeProtocol,validateCommand:validateNativeCommand,validateClientHello:validateNativeClientHello,validateImport:validateNativeImport,validateReconcile:validateNativeReconcile,validateWorkspaceTextRequest,validateWorkspaceTextResult};
const nativeAgentBridge=createNatsumServiceBridge({executor:()=>runtimeState.executor,
 request:(action,params,signal)=>localCall(action,params,undefined,workspace,signal)});
// 插件管理是 ZCode 官方运行时能力，其管理面（ZCodeControl）不依赖会话内核：
// 固定 zcode 路由，渲染层传 executor=auto 时不再撞 native_adapter_missing。
async function requestUserPlugins(action,params,signal){
 // Gloom's settings attachment identifies its user view with system.info().homedir.
 // Bind that exact profile marker to the verified owner. Never select another
 // workspace from this field, or translate a workspace-scoped or session target.
 const [view,...rest]=params.args??[];
 if(params.service==='agent'&&view?.workspacePath===profile&&!view.workspaceIdentity&&!view.sessionId){
  const read=['listPlugins','getPluginsOverview'].includes(params.method)&&view.configScope==='user';
  const desktop=runtimeState.clientMode==='desktop-continuous';
  const update=desktop&&['installPlugin','configurePlugin','setPluginEnabled'].includes(params.method)&&view.scope==='user';
  let mirror=false;
  if(desktop&&params.method==='addPluginMarketplace'&&typeof view.source==='string'&&isAbsolute(view.source)){
   const root=join(profile,'.gloom','plugins','marketplace-sources');
   const inside=path=>{const child=relative(root,path);return Boolean(child&&!child.startsWith('..')&&!isAbsolute(child));};
   mirror=inside(view.source)&&inside(await realpath(view.source));
  }
  if(read||update||mirror)params={...params,args:[{...view,workspacePath:workspace},...rest]};
 }
 return localCall(action,params,undefined,workspace,signal);
}
const pluginAgentBridge=createNatsumServiceBridge({executor:()=>'zcode',request:requestUserPlugins});
services.pluginManagement=createPluginManagementService({gloomAgentService:pluginAgentBridge.service('agent')});
const nativeTaskOwner=createNativeTaskServices({workspace,bridge:nativeAgentBridge,taskIndexRepo:new TaskIndexRepo(undefined,'local'),settingService:{get:async()=>{
 const {value}=await (await localCall('settings',{})).json();return Object.fromEntries(Object.entries(value.values).filter(([key])=>key.startsWith('gloom.')).map(([key,value])=>[key.slice(6),value]));
}}});
services.tasks=nativeTaskOwner.service;
services.session=createGloomSessionService({agentService:nativeAgentBridge.service('agent'),taskIndexSyncer:nativeTaskOwner.syncer});
services.fileWatcher=createNatsumFileWatcher({native:createFileWatcherService(),workspace,profile,ownedPath});
services.git=createGitService({commitMessageGenerator:new GitCommitMessageGenerator({
 currentModelProvider:{readCurrentModel:async()=>{
  const {value}=await (await localCall('settings',{})).json();
  return value.values['gloom.nativeModelSelection']??null;
 }},
 textGenerator:{generateText:async params=>(await (await localCall('modelText',params)).json()).value},
})});
services.gitCheckpoint=createGitCheckpointService();
services.system=createSystemService();
services.outputStyle=createOutputStyleService();
services.subagents=createSubagentsService({homeDir:profile});
const providerServices=await createNatsumProviderServices({profile,workspace});
services.providerSettings=providerServices.providerSettings;
services.taskGroup=createTaskGroupService({
 database:()=>projectIndex.getOrganizationDatabase(),
 resolveTasks:async refs=>{
  const tree=projectRepository.readTree({includeDeleted:true,includeDeletedTasks:true});
  return refs.flatMap(ref=>tree.tasks.filter(row=>row.taskId===ref.taskId&&row.workspacePath===ref.workspacePath&&row.hostId===ref.hostId&&row.workspaceIdentity===ref.workspaceIdentity));
 },
 afterChange:async()=>{runtimeState.historyRevision++;},
});
services.terminal=createTerminalService({isCwdBlocked:cwd=>worktreeRemovalGate.isRemoving(cwd),settingService:{get:async()=>{
 const {value}=await (await localCall('settings',{})).json();
 return Object.fromEntries(Object.entries(value.values).filter(([key])=>key.startsWith('gloom.')).map(([key,item])=>[key.slice(6),item]));
}}});
Object.assign(services,createNatsumWorktreeServices({profile,workspace,repository:async()=>projectRepository,
 terminalService:services.terminal,removalGate:worktreeRemovalGate,
 afterChange:async()=>{runtimeState.historyRevision++;},
 reportActivity:activities=>{runtimeState.worktreeActivities=activities;}}));
const localExtras=createOriginalLocalServices({profile,workspace,fileService:services.file,readProjectTree:()=>projectRepository.readTree({includeDeleted:true,includeDeletedTasks:true})});
Object.assign(services,localExtras);
const provisionOwner=createNatsumProviderProvisioning({profile,providerServices,
 hostPorts:getOriginalLocalHostPorts(localExtras),onError:()=>console.warn('Provider synchronization status changed; inspect its lane status')});
Object.assign(services,provisionOwner.services);
sourceServer=createNatsumSourceServerServices({profile,database:()=>projectIndex.getOrganizationDatabase(),
 projectService:services.project,...getOriginalLocalHostPorts(localExtras)});
Object.assign(services,sourceServer.services);
provisionOwner.bindConnections(sourceServer);
const botOwner=createNatsumBotsServices({profile,workspace,projectService:services.project,
 remoteProjectService:services.remoteProject,...getOriginalLocalHostPorts(localExtras),
 readProjectTree:()=>projectRepository.readTree({includeDeleted:true,includeDeletedTasks:true})});
Object.assign(services,botOwner.services);
const nativeAppControl=createAppControlService({sourceServerId:'local',projects:services.project,tasks:services.tasks,
 agent:nativeAgentBridge.service('agent'),models:electronHostModels,controller:services.windowController,
 discovery:createAppControlDiscoveryDirectory({sourceServerId:'local',projects:services.project,remoteProjects:services.remoteProject}),
 navigation:{openSession:input=>nativeFacade.navigate(input)},
 prepareCreation:input=>services.project.prepareSession(input),
 findCreationReceipts:creationCommand=>projectRepository.findCreationReceipts({creationCommand}),
 reserveFork:target=>{projectRepository.reserveCreatedTask({task:target,projectId:target.projectId,forkedFromTaskId:target.forkedFromTaskId});},
});
const voiceOwner=createNatsumVoiceServices();
Object.assign(services,voiceOwner.services);
const resolveSiteOrigin=async()=>{
 const response=await localCall('clientContent',{op:'info'});
 return (await response.json()).value.origin;
};
const appVersion=process.env.NATSUM_APP_VERSION??JSON.parse(await readFile(new URL('../../natsum-version.json',import.meta.url),'utf8')).version;
const contentOwner=await createNatsumClientContentServices({profile,appVersion,
 resolveOrigin:resolveSiteOrigin,mapContentLease:({leaseId,entry})=>'natsum-files/v1/natsum/content/'+encodeURIComponent(leaseId)+'/'+entry.split('/').map(encodeURIComponent).join('/')});
Object.assign(services,contentOwner.services);
// 只有已发布的客户端场景才可进入本地列表。
services.clientScenes={list:async()=>[]};

const feedbackOwner=await createNatsumFeedbackServices({profile,hostPorts:getOriginalLocalHostPorts(localExtras),
 resolveOrigin:resolveSiteOrigin,rawOrigin:process.env.NATSUM_LOCAL_ORIGIN});
Object.assign(services,feedbackOwner.services);
const mediaOwner=createNatsumMediaPreview({workspace,fileService:services.file});
services.mediaPreview=mediaOwner.service;
const shareOwner=createNatsumConversationShareServices({profile,workspace,resolveOrigin:resolveSiteOrigin,
 readProjects:()=>projectRepository.readTree({includeDeleted:false,includeTasks:false}).projects,
 rawOrigin:process.env.NATSUM_LOCAL_ORIGIN});
Object.assign(services,shareOwner.services);
const schedulerListeners=new Set();
const launch=promisify(execFile);
const sendScheduler=data=>{for(const callback of schedulerListeners)callback({data});};
process.parentPort={on(event,callback){if(event==="message")schedulerListeners.add(callback);return this;},postMessage(message){
 if(message.type==="cron-dispatch-request")void repo.markRunOutcome(message.runId,"running").then(()=>dispatchScheduled(message))
  .then(async result=>{
   // 原调度器只负责认领/派发；完成结果由实际执行者回写，否则原运行记录一直停在运行中。
   await repo.markRunOutcome(message.runId,"succeeded");
   sendScheduler({type:"cron-dispatch-result",runId:message.runId,ok:true,...result});
  })
  .catch(async error=>{
   await repo.markRunOutcome(message.runId,"failed",error.message);
   sendScheduler({type:"cron-dispatch-result",runId:message.runId,ok:false,error:error.message,failureKind:"transient"});
  }).finally(async()=>{
   if(message.runId.includes(":manual:")){
    const run=await repo.getRun(message.runId);
    if(run)await repo.releaseManualClaim(message.automationId,run.workspaceKey);
   }
  });
 if(message.type==="offpeak-dispatch-request")sendScheduler({type:"offpeak-dispatch-result",offPeakTaskId:message.offPeakTaskId,ok:false,error:"当前没有启用远程闲时算力服务",failureKind:"permanent"});
 if(message.type==="scheduler-log" && message.level==="error")process.stderr.write(message.message+"\n");
}};
const schedulerOwner=process.env.NATSUM_LOCAL_ORIGIN?await import("./upstream-scheduler.mjs"):undefined;
const allowed=Object.fromEntries(Object.entries(services).map(([name,service])=>[name,Object.keys(service).filter(key=>typeof service[key]==="function")]));
allowed.automation=['listAutomations','listAllAutomations','createAutomation','updateAutomation','deleteAutomation','setAutomationEnabled','pauseAutomation','restartAutomation','runAutomationNow','listAutomationRuns','deleteAutomationRun'];
allowed.tasks=[...new Set([...allowed.tasks,...taskMethods])].filter(key=>!['disposeAll','disposeAllAndWait'].includes(key));
// The original project-data owner requires a removed project before purge.
allowed.subagents=allowed.subagents.filter(key=>!["prepareRuntimeState","readRuntimeConfig","disposeAll"].includes(key));
allowed.terminal=allowed.terminal.filter(key=>key!=="disposeAll");
allowed.fileWatcher=allowed.fileWatcher.filter(key=>key!=='disposeAll');
allowed.sourceServerManagement=allowed.sourceServerManagement.filter(key=>key!=='dispose');
allowed.bots=allowed.bots.filter(key=>!['disposeAll','disposeAllAndWait'].includes(key));
const serviceEvents=createServiceEvents(services,{ProxyChannel,allowed,checkPaths});
const nativeFacadeEventGroups=new Map();
function facadeEvents(){const key=nativeFacade.scopeKey();if(!nativeFacadeEventGroups.has(key))nativeFacadeEventGroups.set(key,
 createServiceEvents({agent:nativeFacade.service()},{ProxyChannel,allowed:{agent:nativeFacade.methods()},checkPaths}));return nativeFacadeEventGroups.get(key);}
async function ownedPath(item,hostService=false){
 const registered=projectRepository.readTree({includeDeleted:true,includeTasks:false}).projects
  .filter(project=>!project.hostId||project.hostId==='local')
  .flatMap(project=>project.roots.map(root=>root.rootPath));
 const extraOwned=(process.env.NATSUM_EXTRA_OWNED_ROOTS||'').split('\n').filter(Boolean);
 const roots=(await Promise.all([workspace,profile,...registered,...extraOwned].map(async path=>{
  try{return await realpath(path);}catch{return resolve(path);}  // 已删除的注册根也保留为根，否则历史工作区整批 400。
 }))).filter(Boolean);
 // 先做直接成员判定：scope 路径即使目录已删除也按注册根字符串认领，
 // 不走下面的爬升循环（爬升会把不存在的目录改判成祖先路径）。
 const resolvedTarget=resolve(item);
 if(roots.some(root=>{const child=relative(root,resolvedTarget);return child===""||(!child.startsWith("..")&&!isAbsolute(child));}))return;
 let current=resolve(item),suffix=[];
 for(;;){
  try{current=join(await realpath(current),...suffix.reverse());break;}
  catch(error){if(error.code!=="ENOENT")throw error;if((await lstat(current).catch(()=>null))?.isSymbolicLink())throw Error("Symbolic link target is unavailable");const parent=dirname(current);if(parent===current)throw error;suffix.push(basename(current));current=parent;}
 }
 if(!roots.some(root=>{const child=relative(root,current);return child==="" || (!child.startsWith("..")&&!isAbsolute(child));}))throw Error("Path is outside the active workspace and Natsum profile");
}
async function checkPaths(value,relativeTo,hostService=false){
 if(value instanceof Uint8Array || value instanceof ArrayBuffer)return;
 if(!value || typeof value!=="object")return;
 for(const [key,item] of Object.entries(value)){
  if(typeof item==="string" && /(?:path|directory|dir|cwd)$/i.test(key)){
   if(!isAbsolute(item)&&!relativeTo)throw Error("An absolute workspace path is required");
   await ownedPath(isAbsolute(item)?item:resolve(relativeTo,item),hostService);
  }else if(Array.isArray(item) && /(?:paths|directories|dirs)$/i.test(key)){
   for(const path of item){if(typeof path!=="string" || !isAbsolute(path)&&!relativeTo)throw Error("Invalid workspace path");await ownedPath(isAbsolute(path)?path:resolve(relativeTo,path),hostService);}
  }else if(typeof item==="object")await checkPaths(item,relativeTo,hostService);
 }
}
function remoteSyncPath(value){
 // Only mapping metadata may refer to a different device. It can run Windows.
 if(typeof value!=='string'||value.includes('\0')||!isAbsolute(value)&&!win32.isAbsolute(value))
  throw Error('Invalid remote sync path');
}
function syncPathArguments(service,method,args){
 // Inspect a projection for local filesystem access. The native importer still
 // receives the full payload and validates destinations, archives and hashes.
 if(!['skillSync','mcpSync','pluginSync','userConfigSync'].includes(service))return args;
 const [request,...rest]=args;
 if(request&&['getSyncContentHashes','exportSyncItems'].includes(method)){
  const {targetHomeDir,workspace:scope,...local}=request;
  if(targetHomeDir!==undefined)remoteSyncPath(targetHomeDir);
  if(scope){
   const {targetWorkspacePath,...source}=scope;
   remoteSyncPath(targetWorkspacePath);
   local.workspace=source;
  }
  return [local,...rest];
 }
 if(method!=='importSyncItems'||!request?.payload)return args;
 const {sourceHomeDir,sourceWorkspacePath,...payload}=request.payload;
 remoteSyncPath(sourceHomeDir);
 if(sourceWorkspacePath!==undefined)remoteSyncPath(sourceWorkspacePath);
 if(service==='userConfigSync'&&request.category==='commands'&&Array.isArray(payload.items)){
  payload.items=payload.items.map(({relativePath,...item})=>{
   if(typeof relativePath!=='string'||!/\.md$/iu.test(relativePath)||
      relativePath.split('/').some(part=>!part||part.startsWith('.')||/[\\:\0]/u.test(part)))
    throw Error('Invalid sync command path');
   return item;
  });
 }
 return [{...request,payload},...rest];
}
async function dispatch({service,method,args=[]}){
 if(runtimeState.clientMode!=='desktop-continuous'&&
   ['skillSync','mcpSync','pluginSync','userConfigSync','settingsSync'].includes(service)&&
   ['importSyncItems','exportSyncItems','importMarketplaceSourceArchive','exportMarketplaceSourceArchive','importSelected','copyClaudeAgentsFileToGloomAgentsFile'].includes(method))
  throw Object.assign(Error('data-sync.desktop-only'),{code:'desktop_only'});
 if(service==='providerProvisioningStatus'&&runtimeState.clientMode!=='desktop-continuous')throw Object.assign(Error('Provider synchronization controls require the local desktop'),{code:'feature_disabled'});
 if(service==="events")return serviceEvents.call(method,args);
 // The watcher validates canonical workspace paths and the one exact native
 // workflow directory; other shared file operations retain the normal guard.
 if(service==='fileWatcher'&&method==='watch')return services.fileWatcher.watch(...args);
 if(service==='settingsSchema'&&['validatePatch','validateClearFields'].includes(method))return services.settingsSchema[method](...args);
 // Pure original response-schema validation performs no filesystem access.
 if(service==='nativeProtocol'&&['decode','validateImport','validateWorkspaceTextRequest','validateWorkspaceTextResult'].includes(method))return services.nativeProtocol[method](...args);
 // GenUI model state is arbitrary bounded JSON. A widget key named "path"
 // is data, not a file request. Keep checking both real document paths.
 if(service==='nativeProtocol'&&method==='validateCommand'){
  const envelope=args[0]?.envelope,body=envelope?.payload;
  if(envelope?.type==='sendText'&&body?.source?.kind==='genUi'&&Array.isArray(body.genUiContext)){
   const result=services.nativeProtocol.validateCommand(...args);
   const payload={...body,genUiContext:body.genUiContext.map(({path})=>({path}))};
   await checkPaths([{...args[0],envelope:{...envelope,payload}}]);
   return result;
  }
 }
 // Projection builders only validate and encode adapter-supplied facts. Row
 // payloads may legitimately carry paths outside the workspace (tool call
 // arguments), so the owned-path guard must not gate them.
 if(service==='nativeProjection'&&typeof services.nativeProjection[method]==='function')return services.nativeProjection[method](...args);
 // Project navigation explicitly chooses another directory. Keep its native
 // directory validation, while ordinary file operations retain workspace bounds.
 if(service==="project"){
  if(!allowed.project.includes(method))throw Error("Unsupported project operation");
  return services.project[method](...args);
 }
 // These original factories validate explicit host connection descriptors;
 // their remote paths/SSH keys are not files inside the active workspace.
 if(['remoteProject','sourceServerManagement','windowProjectChanges','bots'].includes(service)){
  if(!allowed[service]?.includes(method)||/^on[A-Z]/.test(method))throw Error('Unsupported host service operation');
  return services[service][method](...args);
 }
 if(service==="terminal"&&method==="create"&&args[0]&&typeof args[0]==='object'&&args[0].cwd===undefined)args=[{...args[0],cwd:workspace}];
 await checkPaths(syncPathArguments(service,method,args),["git","gitCheckpoint"].includes(service)?args[0]?.workspacePath??workspace:undefined,
  ['terminal','managedWorktree','managedWorktreeInventory'].includes(service));
 if(/^on[A-Z]/.test(method))throw Error("Service events require a subscription");
 if(service==="outputStyle"){
  for(const name of [args[0]?.id,args[0]?.styleId,args[0]?.config?.name].filter(value=>value!==undefined))
   if(typeof name!=="string"||!name.trim()||name.length>256||/[\\/\0]/.test(name)||[".",".."].includes(name))throw Error("Invalid output style name");
 }
 if(service==="commands" && ["writeCommandFile","updateCommandFile"].includes(method)){
  const name=args[0]?.config?.name;
  if(typeof name!=="string" || name.length>256 || name.includes("\\") || name.includes("\0") || name.replace(/^\//,"").split("/").some(part=>!part || part==="." || part===".."))throw Error("Invalid command name");
 }
 if(service==="runtime"&&method==="describe")return allowed;
 if(service==="runtime"&&method==="state"){
  const pending=[...runtimeState.pending.values()].filter(row=>!args[0]?.sessionId||row.sessionId===args[0].sessionId);
  return {pendingApprovals:pending.filter(row=>row.kind==="approval"),pendingQuestions:pending.filter(row=>row.kind==="question"),
   activeJobs:runtimeState.activeJobs,historyRevision:runtimeState.historyRevision};
 }
 if(service==="tasks" && taskMethods.includes(method)&&!["previewArchivedTaskDeletion","previewArchivedTaskDeletions","permanentlyDeleteArchivedTask"].includes(method))return tasks(method,args);
 if(service==="platform"&&nativePlatformMethods.includes(method))return dispatchNativePlatform(method,args);
 if(service==="platform" && ["openInFileManager","openExternalFile","openExternal"].includes(method)){
  const target=args[0];
  if(typeof target!=="string" || target.includes("\0"))throw Error("Invalid open target");
  if(method==="openExternal"){
   const url=new URL(target);
   if(!["https:","http:"].includes(url.protocol) || url.username || url.password)throw Error("Unsupported URL");
  }else await ownedPath(target);
  if(process.platform==="darwin")await launch("/usr/bin/open",[...(method==="openInFileManager"?["-R"]:[]),"--",target],{timeout:10000});
  else if(process.env.WSL_DISTRO_NAME && method!=="openExternal"){
   const result=await launch("wslpath",["-w",target],{timeout:3000});
   await launch("explorer.exe",[result.stdout.trim()],{timeout:10000});
  }else await launch("xdg-open",[target],{timeout:10000});
  return {success:true};
 }
 if(service==="runtime"&&method==="promptContext"){
  let prompt=args[0]?.prompt;
  if(typeof prompt!=="string" || prompt.length>1024*1024)throw Error("Invalid prompt");
  const slash=/^\/([^\s]+)(?:\s+([\s\S]*))?$/.exec(prompt.trim());
  if(slash){
   const listed=await services.commands.list({workspacePath:workspace});
   const command=listed.commands.find(row=>row.name.replace(/^\//,"")===slash[1] && row.enabled);
   // 手工键入与选择原生菜单走同一路径。Gloom 已启用模板优先，
   // 其余 CLI 命令保留引号、变量和参数，不把记忆或锚定追加到 $@。
   if(!command && args[0]?.preserveNativeCommand && !slash[1].includes("/") && !slash[1].includes("\\")){
    return {prompt,nativeCommand:true};
   }
   if(command)prompt=expandCustomCommandPrompt({args:slash[2]||"",command:{content:command.prompt,metadata:{name:command.name.replace(/^\//,""),scope:command.scope==="project"?"project":"user",source:command.location?.source||"gloom",skills:[]}}}).prompt;
  }
  const plugins=await resolvePluginContext({profile,workspace,prompt,agent:pluginAgentBridge.service('agent')});
  return mergeSkillContext({workspace,prompt,plugins,skills:services.skills});
 }
 if(service==="memory")await ownedPath(process.env.NATSUM_PROJECT_MEMORY_ROOT);
 if(service==="memory"&&method==="context"){
  const workspaceId=getWorkspaceHash(workspace),fileName="MEMORY.md";
  const filePath=join(process.env.NATSUM_PROJECT_MEMORY_ROOT,workspaceId,"memory",fileName);
  try{await ownedPath(filePath);return {filePath,...await services.memory.readProjectMemoryFile({workspaceId,fileName})};}
  catch{return {filePath,content:""};}
 }
 if(service==="hooks"&&method==="nativeSettings"){
  const loaded=await services.hooks.loadHooks({workspacePath:workspace,scope:"user"});
  const result={};
  if(!loaded.hooksEnabled)return result;
  for(const hook of loaded.hooks){
   if(!hook.enabled || hook.workspaceHook || hook.location?.scope!=="user")continue;
   const command=hook.type==="command" && typeof hook.shell==="string" ? {command:hook.shell,args:["-c",hook.command]} : {command:hook.command,...(hook.args?{args:hook.args}:{})};
   const entry={type:"command",...command,...(hook.timeout?{timeout:hook.timeout}:{}),...(hook.async?{async:true}:{}),...(hook.statusMessage?{statusMessage:hook.statusMessage}:{})};
   (result[hook.event]??=[]).push({...(hook.matcher?{matcher:hook.matcher}:{}),hooks:[entry]});
  }
  return result;
 }
 if(service==="automation"){
  const p=args[0] ?? {},scope={workspacePath:workspace};
  if(p.automationId)accountOwners.check(p.automationId,runtimeState.account);
  if(['createAutomation','updateAutomation'].includes(method)&&p.modelSelection?.providerId==='DeekSuck'&&!runtimeState.account)throw Error('请先登录 DeekSuck 后保存本站模型自动化');
  switch(method){
   case "listAllAutomations":return (await automation.list()).filter(row=>accountOwners.allowed(row.automationId,runtimeState.account));
   case "listAutomations":return (await automation.list(scope)).filter(row=>accountOwners.allowed(row.automationId,runtimeState.account));
   case "createAutomation":{const row=await automation.create({...p,workspacePath:workspace});await accountOwners.bind(row,runtimeState.account);return row;}
   case "updateAutomation":{const row=await automation.update(p.automationId,p,scope);await accountOwners.bind(row,runtimeState.account);return row;}
   case "deleteAutomation":{const result=await automation.delete(p.automationId,scope);if(result)await accountOwners.remove(p.automationId);return result;}
   case "setAutomationEnabled":return automation.setEnabled(p.automationId,p.enabled,scope);
   case "pauseAutomation":return automation.pause(p.automationId,scope);
   case "restartAutomation":return automation.restart(p.automationId,scope);
   case "runAutomationNow":{
    if(!process.env.NATSUM_LOCAL_ORIGIN)throw Error("Natsum execution service is unavailable");
    const claimed=await automation.runNow(p.automationId,scope);
    if(!claimed)return {status:"duplicate"};
    // runNow 已原子认领，不能再丢给只扫描未认领任务的 scheduler-wake。
    // 复用原 repo 认领/结算规则，将这次认领直接交给同一个本地执行适配器。
    const {automation:row,run}=claimed;
    const heartbeat=setInterval(()=>void repo.touchManualClaim(row.automationId,row.workspaceKey).catch(()=>{}),60000);
    void repo.markRunOutcome(run.runId,"running")
     .then(()=>dispatchScheduled({...row,runId:run.runId}))
     .then(async result=>{
      await repo.markManualRunDispatched({runId:run.runId,sessionId:result.sessionId,dispatchedAt:Date.now()});
      await repo.markRunOutcome(run.runId,"succeeded");
     })
     .catch(async error=>{
      await repo.markRunDispatch({runId:run.runId,dispatchStatus:"failed_to_dispatch",error:error.message});
      await repo.markRunOutcome(run.runId,"failed",error.message);
     })
     .finally(async()=>{clearInterval(heartbeat);await repo.releaseManualClaim(row.automationId,row.workspaceKey);});
    return {status:"queued"};
   }
   case "listAutomationRuns":return automation.listRuns(p.automationId,scope);
   case "deleteAutomationRun":{
    const run=await repo.getRun(p.runId);
    if(run)accountOwners.check(run.automationId,runtimeState.account);
    return automation.deleteRun(p.runId,scope);
   }
  }
 }
 if(!allowed[service]?.includes(method)||typeof services[service]?.[method]!=="function")throw Error("Unsupported local service operation");
 return services[service][method](...args);
}
async function handleRequest(line){
 let request;
 try{
  request=decodeServiceWire(JSON.parse(line));
  const account=accountContext(request.account);
  runtimeState.account=account;
  const value=await withLocalAccount(account,()=>{
   if(request.op==='account')return {updated:true};
   if(request.op==='contentLease')return contentOwner.resolveContentLease(request.params);
   if(request.op==='mediaResource')return mediaOwner.resolveResource(request.params);
   if(request.op==='providerProvisioningChanged'){
    void provisionOwner.sourceChanged('account-settings').catch(()=>console.warn('Provider synchronization deferred; inspect lane status'));
    return {scheduled:true};
   }
   if(request.op==='electronHost'){
    if(/^(automationRepository|offPeakRepository)\./.test(request.method))return callElectronPrivateRepository({automationRepository:repo,offPeakRepository:schedulerOwner?.natsumHostOffPeakRepo},request.method,request.args);
    if(['setting.get','setting.update'].includes(request.method))return callElectronPrivateSetting(getOriginalLocalHostPorts(localExtras),localExtras.settingsSchema,request.method,request.args);
    if(request.method==='modelSelection.getView'){
     if(!Array.isArray(request.args)||request.args.length>1)throw Error('Invalid private model-view arguments');
     return electronHostModels.getView(request.args[0]);
    }
    return callElectronPrivateProject(projectRepository,request.method,request.args);
   }
   if(request.op==='provider'){
    if(!['listRoutes','resolveRoute','mapRequest'].includes(request.method)||!Array.isArray(request.args))throw Error('Unsupported internal provider operation');
    return providerServices.providerRuntime[request.method](...request.args);
   }
   if(request.op==='nativeAgent'){
    if(request.method==='describe')return nativeFacade.methods();
    if(request.executor!=='zcode'||!Array.isArray(request.args))throw Error('Original Agent requires the ZCode native adapter');
    if(request.method==='__prepareSession')return nativeFacade.prepareSession(request.args[0]);
    return nativeFacade.call(request.method,request.args);
   }
   if(request.op==='nativeDeletion'){
    // Only the owning Python worker sends this after a correlated original
    // V4 ACK. It is not a public service or an arbitrary profile purge.
    const params=request.params;
    if(!params||typeof params!=='object'||Array.isArray(params)||Object.keys(params).some(key=>!['workspace','sessionIds'].includes(key))
      ||params.workspace!==workspace||!Array.isArray(params.sessionIds)||params.sessionIds.length>10000
      ||params.sessionIds.some(id=>typeof id!=='string'||! /^[A-Za-z0-9_-]{1,256}$/.test(id))
      ||new Set(params.sessionIds).size!==params.sessionIds.length)throw Error('Invalid private native deletion acknowledgement');
    const sessionIds=[...params.sessionIds];
    if(!sessionIds.length)return {sessionIds};
    return projectIndex.completePermanentDeletion({workspacePath:workspace,taskId:sessionIds[0]},sessionIds)
      .then(async()=>{await notifyProjectDirectory();return {sessionIds};});
   }
   if(request.op==='nativeAgentPrepare')return nativeFacade.prepareSession(request.params);
   if(request.op==='nativeAppTask'){
    // Only the authenticated Host can supply a snapshot from the owned
    // execution ledger. The original syncer reconciles the session before it
    // becomes visible/targetable in AppControl's project tree.
    const snapshot=request.snapshot;
    if(snapshot?.session?.workspace?.workspacePath!==workspace||!snapshot.session.sessionId)throw Error('Invalid Host session workspace');
    return nativeTaskOwner.syncer.syncSnapshotAndBroadcast(snapshot,{broadcastReason:'task_meta_changed'})
     .then(async()=>{await notifyProjectDirectory();return true;});
   }
   if(request.op==='nativeAgentEvents'){
    if(request.executor!=='zcode')throw Error('Original Agent events require ZCode');
    return facadeEvents().call(request.method,request.args);
   }
   if(request.op==='worktree'){
    if(request.method==='begin')return worktreeSessionGate.begin(request.params);
    if(request.method==='end')return worktreeSessionGate.end(request.params?.token);
    throw Error('Unsupported internal worktree operation');
   }
   if(request.op==='sourceServer'){
    if(request.method==='status')return {ownerPid:Number(process.env.NATSUM_OWNER_PID),workspace,sourceApi:sourceApi?.status()??null,worktreeActivities:runtimeState.worktreeActivities??[]};
    if(request.method==='close')return sourceApi?sourceApi.close().then(()=>{sourceApi=undefined;return {closed:true};}):{closed:true};
    if(request.method!=='serve'||sourceApi)throw Error('Source Server API is already running or the operation is invalid');
    if(!request.params||Object.keys(request.params).some(key=>!['serverId','authToken','port','host'].includes(key)))throw Error('Invalid Source Server owner options');
    sourceApi=createNatsumSourceApiOwner({registry:{...services,setting:getOriginalLocalHostPorts(localExtras).settingService,providerProvisioningTarget:provisionOwner.target},profile,workspace,
     readProjects:()=>projectRepository.readTree({includeDeleted:false,includeTasks:false}).projects,...request.params});
    return sourceApi.start().then(server=>({port:server.address().port,host:request.params?.host??'127.0.0.1',serverId:request.params?.serverId}));
   }
   return dispatch(request);
  },{clientMode:request.clientMode==='web-remote-replayable'?'web-remote-replayable':'desktop-continuous',executor:request.executor??'auto',nativeAttachmentId:request.attachmentId});
  process.stdout.write(JSON.stringify(encodeServiceWire({id:request.id,ok:true,value:value??null}))+"\n");
 }catch(error){process.stdout.write(JSON.stringify(encodeServiceWire({id:request?.id,ok:false,error:{code:typeof error.code==='string'?error.code:"local_service_error",message:error.message,
  ...(['nativeAgent','nativeAgentEvents'].includes(request?.op)&&(typeof error.code==='number'||error.data!==undefined)?{details:{code:error.code,...(error.data!==undefined?{data:error.data}:{})}}:{})}}))+"\n");}
}
const inFlight=new Set();
for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
 const pending=handleRequest(line);inFlight.add(pending);
 void pending.finally(()=>inFlight.delete(pending));
}
await Promise.allSettled(inFlight);

sendScheduler({type:"scheduler-dispose"});
serviceEvents.dispose();
for(const events of nativeFacadeEventGroups.values())events.dispose();
windowController.dispose();
await sourceApi?.close();
await botOwner.dispose();
await voiceOwner.dispose();
await contentOwner.dispose();
await feedbackOwner.dispose();
await mediaOwner.dispose();
shareOwner.dispose();
provisionOwner.dispose();
await sourceServer.dispose();
nativeAgentBridge.dispose();
await nativeFacade.dispose();
worktreeSessionGate.dispose();
await providerServices.dispose();
for(const service of Object.values(services))service.disposeAll?.();
projectIndex.close();
await removeSourceOwnerReceipt();
