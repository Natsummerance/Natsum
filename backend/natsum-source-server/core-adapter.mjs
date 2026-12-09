// Ports consumed by the unchanged original runServerCore lifecycle.
import {createNatsumServiceBridge} from '../natsum-core/src/upstream-window-controller.mjs';
import {serviceDescriptors} from '../natsum-core/src/upstream-source-server.mjs';
import {acquireNatsumSourceOwner} from './owner-runtime.mjs';
const contexts=new WeakMap();

export async function createServerHostServices(options){
 const owner=await acquireNatsumSourceOwner({serverRoot:process.env.GLOOM_SERVER_ROOT});
 let bridge,interval;
 try{
  const request=async(_action,body,signal)=>{
   const value=await owner.request('sourceService',{workspacePath:owner.workspace,request:body},signal);
   return Response.json({value});
  };
  bridge=createNatsumServiceBridge({request,executor:()=>process.env.NATSUM_SOURCE_EXECUTOR??'auto',onError:error=>{
   // Resource protocol errors must be visible; never log request/response text.
   process.stderr.write('Natsum source event transport: '+(error.code??error.name)+'\n');
  }});
  const description=await owner.request('sourceService',{workspacePath:owner.workspace,request:{service:'runtime',method:'describe',args:[]}});
  for(const event of ['onAgentRuntimeLifecycle','onDynamicConversationTelemetryFact'])
   if(!description.agent?.includes(event))throw Object.assign(Error('Natsum native activity producer is not connected: '+event),{code:'natsum_source_activity_adapter_incomplete'});
  const services=new serviceDescriptors.ServiceCollection().register(serviceDescriptors.IGloomAgentService,bridge.service('agent'));
  let activityKey;
  const updateActivity=async()=>{
   const status=await owner.request('sourceApiControl',{method:'status'});
   const activities=status.worktreeActivities??[];const key=JSON.stringify(activities);
   if(key!==activityKey){activityKey=key;options.worktreeActivityReporter?.onDidChangeWorktreeActivities(activities);}
  };
  await updateActivity();interval=setInterval(()=>void updateActivity().catch(()=>{
   process.send?.({type:'fatal',message:'Natsum source activity connection was lost'});
  }),1000);interval.unref?.();
  contexts.set(services,{owner,bridge,interval,apiStarted:false});
  const migrationFailedPathCount=await owner.request('sourceService',{workspacePath:owner.workspace,request:{service:'sourceServerWorkspace',method:'getFailedPathCount',args:[]}});
  return {services,migrationFailedPathCount};
 }catch(error){clearInterval(interval);bridge?.dispose();await owner.release();throw error;}
}

export async function createCoreHttpServer(services,options){
 const context=contexts.get(services);if(!context)throw Error('Natsum Source registry owner is missing');
 const address=await context.owner.request('sourceApiControl',{method:'serve',params:{serverId:options.serverId,authToken:options.ingressToken,port:0,host:'127.0.0.1'}});
 context.apiStarted=true;
 return {host:address.host,port:address.port,async close(){
  if(!context.apiStarted)return;context.apiStarted=false;
  await context.owner.request('sourceApiControl',{method:'close'});
 }};
}

export async function disposeServiceResourcesAndWait(services){
 const context=contexts.get(services);if(!context)return;
 contexts.delete(services);clearInterval(context.interval);context.bridge.dispose();
 if(context.apiStarted)await context.owner.request('sourceApiControl',{method:'close'}).catch(()=>{});
 await context.owner.release();
}
