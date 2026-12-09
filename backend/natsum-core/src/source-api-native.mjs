// Identity seam between the unchanged original source-server protocol and the
// current Natsum HTTP owners. Only validated aliases enter the private endpoint.
import {realpathSync} from 'node:fs';
import {join,isAbsolute} from 'node:path';
import {createNatsumServiceBridge} from './upstream-window-controller.mjs';
import {createNatsumSourceServerApi} from './source-server.mjs';
import {SourceServerWorkspaceAliasRepo,createSourceServerWorkspaceService,SourceServerWorkspaceIdentityMapper,
 buildServerRemoteWorkspaceIdentity,mapNatsumSourceTopicWireEvent,TopicWireFrameAssembler,
 sessionsIndexTopicFrameSchema,conversationTopicFrameSchema,workspaceConfigTopicFrameSchema} from './upstream-source-server.mjs';
import {localCall,runtimeState} from './local-dispatch.mjs';

export function createNatsumSourceApiOwner({registry,profile,workspace,serverId,authToken,port=0,host='127.0.0.1',
 readProjects,call=localCall,account=runtimeState.account,executor=runtimeState.executor,onError=()=>{}}){
 const mapper=new SourceServerWorkspaceIdentityMapper(),scopes=new Map(),subscriptions=new Map();
 const canonical=value=>typeof value==='string'&&isAbsolute(value)?realpathSync(value):null;
 const launch=canonical(workspace);
 function permitted(path){
  return path===launch||readProjects().some(project=>!project.deleted&&(!project.hostId||project.hostId==='local')&&project.roots.some(root=>{try{return canonical(root.rootPath)===path;}catch{return false;}}));
 }
 const aliases=createSourceServerWorkspaceService(new SourceServerWorkspaceAliasRepo({
  taskDbPath:join(profile,'.gloom/v2/tasks-index.sqlite'),sessionDbPath:join(profile,'.gloom/cli/session.db'),backupRoot:join(profile,'source-alias-backups')}),{
  defaultWorkspaceIdentity:path=>buildServerRemoteWorkspaceIdentity({serverId,workspacePath:path}),
  onResolved:({workspacePath,canonicalWorkspaceKey})=>{
   const stable=buildServerRemoteWorkspaceIdentity({serverId,workspacePath});
   const scope={path:workspacePath,canonical:canonicalWorkspaceKey,stable};scopes.set(workspacePath,scope);
   mapper.register({stableIdentity:stable,canonicalIdentity:canonicalWorkspaceKey});
  }});
 const scopedAliases={...aliases,async resolveWorkspace(request){
  const path=canonical(request?.workspacePath);if(!path||!permitted(path))throw Error('source_workspace_not_registered');
  return aliases.resolveWorkspace({...request,workspacePath:path});
 }};
 function findScope(value){
  if(!value||typeof value!=='object')return undefined;
  if(typeof value.workspacePath==='string')return scopes.get(canonical(value.workspacePath));
  for(const key of ['workspaceIdentity','workspaceKey','workspaceId'])if(typeof value[key]==='string'){
   const scope=[...scopes.values()].find(row=>[row.canonical,row.stable].includes(value[key]));if(scope)return scope;
  }
  if(value.arg)return findScope(value.arg);
 }
 const topic=(value,from,to)=>typeof value==='string'&&['sessions-index/','workspace-config/'].some(prefix=>value===prefix+from)?value.slice(0,value.indexOf('/')+1)+to:value;
 function transform(value,scope,direction){
  if(Array.isArray(value))return value.map(item=>transform(item,scope,direction));
  if(!value||typeof value!=='object'||ArrayBuffer.isView(value)||value instanceof ArrayBuffer)return value;
  // Original physical frames are decoded/re-encoded by the original typed
  // assembler below. Never string-replace inside their encoded payload.
  if(value.wireVersion&&['complete','fragment'].includes(value.kind))return value;
  const current=findScope(value)??scope,out={};
  for(const [key,item] of Object.entries(value)){
   if(key==='workspaceIdentity'&&direction==='incoming'){
    if(!current||![current.canonical,current.stable].includes(item))throw Error('source_workspace_identity_mismatch');
    continue;
   }
   if(['workspaceKey','workspaceId','workspaceIdentity'].includes(key)&&typeof item==='string'&&current){
    out[key]=direction==='incoming'&&[current.canonical,current.stable].includes(item)?current.path:direction==='outgoing'&&item===current.path?current.canonical:item;
   }else if(key==='topic'&&typeof item==='string'&&current){
    out[key]=direction==='incoming'?topic(topic(item,current.stable,current.path),current.canonical,current.path):topic(item,current.path,current.canonical);
   }else out[key]=transform(item,current,direction);
  }
  if(direction==='outgoing'&&current&&value.workspacePath===current.path&&(value.taskId||value.sessionId)&&!out.workspaceIdentity)out.workspaceIdentity=current.canonical;
  return out;
 }
 const bridge=createNatsumServiceBridge({executor:()=>executor,onError,request:async(_action,request,signal)=>{
  const first=request.args?.[0];let scope=findScope(first);
  if(request.service==='events')scope=subscriptions.get(first?.id)??scope;
  scope??=scopes.get(launch);
  if(!scope)throw Error('source_workspace_not_resolved');
  if(request.service==='events'&&request.method==='subscribe')subscriptions.set(first.id,scope);
  const response=await call('sourceService',{workspacePath:scope.path,request:transform(request,scope,'incoming')},account,scope.path,signal);
  const data=await response.json();
  if(request.service==='events'&&request.method==='unsubscribe')subscriptions.delete(first.id);
  return Response.json({...data,...('value'in data?{value:transform(data.value,scope,'outgoing')}:{})},{status:response.status});
 }});
 const native={};
 const wireSchemas={onDynamicSessionsIndexFrame:sessionsIndexTopicFrameSchema,onDynamicConversationFrame:conversationTopicFrameSchema,onDynamicWorkspaceConfigFrame:workspaceConfigTopicFrameSchema};
 for(const name of ['agent','session','tasks'])native[name]=new Proxy(bridge.service(name),{get(target,key){
  const original=Reflect.get(target,key);
  if(typeof key!=='string'||!wireSchemas[key])return original;
  return arg=>{
   const scope=findScope(arg);if(!scope)throw Error('source_workspace_not_resolved');
   return mapNatsumSourceTopicWireEvent(original(arg),{mapOutgoing:value=>transform(value,scope,'outgoing')},()=>new TopicWireFrameAssembler(wireSchemas[key]));
  };
 }});
 let server;const sockets=new Set();
 return {async start(){
   // Original aliases validate before any native service proxy can be used.
   await scopedAliases.resolveWorkspace({workspacePath:launch});
   server=createNatsumSourceServerApi({...registry,...native,sourceServerWorkspace:scopedAliases},{port,host,authToken,serverId,workspaceIdentityMapper:mapper});
   server.on('connection',socket=>{sockets.add(socket);socket.once('close',()=>sockets.delete(socket));});
   await new Promise((resolve,reject)=>{if(server.listening)return resolve();server.once('listening',resolve);server.once('error',reject);});
   return server;
  },mapper,scopes,status:()=>server?.listening?{port:server.address().port,host,serverId}:null,
  async close(){bridge.dispose();subscriptions.clear();if(server){for(const socket of sockets)socket.destroy();server.closeAllConnections?.();await new Promise(resolve=>server.close(resolve));}},
 };
}
