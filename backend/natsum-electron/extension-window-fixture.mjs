// Engineering Window Host: all business services below are the real original
// factories/proxies. Only the workspace/backend used by the test is synthetic.
import {installSourceDependencyResolution} from './dependency-resolution.mjs';
installSourceDependencyResolution();
const {natsumElectronOwnerFromEnvironment}=await import('./owner-transport.mjs');
const {createNatsumElectronHostRegistry}=await import('./host-registry.mjs');
const {createPluginSandboxRegistrationBridge,wrapElectronPort,mainToExtensionWindowMessageSchema}=await import('./dist/upstream-host.mjs');
const {createNatsumServiceBridge,createWindowHostControllerRuntime}=await import('../natsum-core/src/upstream-window-controller.mjs');
const owner=natsumElectronOwnerFromEnvironment();
await owner.verify();
const send=message=>process.parentPort.postMessage(message);
const fail=error=>{send({type:'fixture-error',error:String(error),stack:error?.stack});process.exit(1);};
process.on('uncaughtException',fail);process.on('unhandledRejection',fail);
const bridge=createNatsumServiceBridge({request:owner.request,executor:()=> 'zcode',workspacePath:()=>owner.context.workspace,onError:fail});
const tasks=bridge.service('tasks'),agent=bridge.service('agent');
const controller=createWindowHostControllerRuntime({createId:()=>crypto.randomUUID(),
 readHostTaskList:query=>tasks.listTaskList(query),resolveSource:scope=>{
  if(scope.workspaceIdentity||scope.workspacePath!==owner.context.workspace)return null;
  return {scope:{kind:'local',workspacePath:scope.workspacePath},taskService:tasks,agentService:agent,sourceAvailability:'online'};
 },onSourceError:(_scope,_method,error)=>fail(error)});
const sandbox=createPluginSandboxRegistrationBridge({send});
const registry=createNatsumElectronHostRegistry({owner,executor:()=> 'zcode',
 taskRows:{read:()=>controller.readTaskRows(),subscribe:listener=>controller.subscribeTaskRows(listener)},
 postToMain:send,registerSandbox:sandbox.register,onError:fail});
const service=registry.services.extensions;
const {readFile}=await import('node:fs/promises');
const catalog=JSON.parse(await readFile(new URL('./dist/service-catalog.json',import.meta.url),'utf8'));
const hostBindings=[];
for(const {service:name,members} of catalog){
 if(!['extensions','extensionViews','extensionGrants','genUi','pluginUiBridge','pluginUiSampling','pluginUiAppTools'].includes(name))continue;
 const instance=registry.runtime.services[name];
 if(!instance||registry.services[name]!==instance)throw Error('Missing original host service '+name);
 for(const key of members){
  if(typeof instance[key]!=='function')throw Error('Missing host member '+name+'.'+key);
  hostBindings.push(name+'.'+key);
 }
}
const pluginId=process.env.NATSUM_FIXTURE_PLUGIN;
let status,contribution,table,reported=0;
async function report(){
 if(status?.state!=='running'||contribution?.gen!==status.gen||!table?.rev||reported>=status.gen)return;
 const extension=contribution.extensions.find(row=>row.pluginId===pluginId);
 if(extension?.state==='failed')throw Error('Extension activation failed: '+extension.reason);
 if(extension?.state!=='active')return;
 reported=status.gen;
 const query='proof'+status.gen;
 const found=await service.provideMentionItems({entry:pluginId+'/items',query,scope:{kind:'app'},seq:status.gen});
 const items=found.items??found;
 if(items.length!==3||items[0].insertText!=='E2E_MENTION_INSERT['+query+'#1]')throw Error('Unexpected mention result: '+JSON.stringify(found).slice(0,240));
 const logs=await service.getLogs({});
 send({type:'fixture-generation',gen:status.gen,mentions:items.length,plugins:table.plugins.length,extensionCount:contribution.extensions.length,
  logCount:logs.entries.length,originalRegistry:true,hostBindings});
}
service.onDynamicHostStatus()(value=>{status=value;void report().catch(fail);});
service.onDynamicContributions()(value=>{
 if(value.kind==='static')table=value.table;
 if(value.kind==='snapshot')contribution=value;
 void report().catch(fail);
});
process.parentPort.on('message',event=>{
 const message=event.data;
 if(message.type==='fixture-reload'){void service.reload().catch(fail);return;}
 if(message.type==='fixture-dispose'){
  registry.dispose();controller.dispose();bridge.dispose();sandbox.dispose();send({type:'fixture-disposed'});process.exit(0);return;
 }
 if(message.type==='plugin-sandbox-register-result'){sandbox.accept(message);return;}
 const parsed=mainToExtensionWindowMessageSchema.safeParse(message);
 if(parsed.success){const port=event.ports[0];registry.runtime.receiveControl(parsed.data,port?{port:wrapElectronPort(port),onClose:listener=>port.once('close',listener)}:undefined);}
});
registry.runtime.announceReady();
