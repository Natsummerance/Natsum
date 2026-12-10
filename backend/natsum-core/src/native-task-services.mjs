// Compose the original task queue, event mapper and index syncer with the
// existing native owner. This module never generates or writes conversations.
import {createGloomTaskServiceAdapter,createGloomTaskIndexSyncer} from './upstream-services.mjs';
export function createNativeTaskServices({workspace,bridge,taskIndexRepo,settingService}){
 const upstream=bridge.service('agent');
 const agent=new Proxy(upstream,{get(target,key){
  // The Python Server owns process lifetime. Releasing this original facade
  // disconnects its observations; it must not kill an unrelated native run.
  if(key==='disposeAll')return ()=>{};
  if(key==='disposeAllAndWait')return async()=>{};
  return Reflect.get(target,key);
 }});
 const syncer=createGloomTaskIndexSyncer({agentService:agent,taskIndexRepo});
 const original=createGloomTaskServiceAdapter({gloomAgentService:agent,taskIndexSyncer:syncer,taskIndexRepo,settingService});
 const retained=new Map();
 const service=Object.fromEntries(Object.keys(original).map(method=>[method,(...args)=>{
  if(args[0]&&typeof args[0]==='object'&&typeof args[0].taskId==='string')
   original.onDynamicTaskEvent({taskId:args[0].taskId,workspacePath:args[0].workspacePath??workspace,workspaceIdentity:args[0].workspaceIdentity});
  return original[method](...args);
 }]));
 service.onDynamicStreamEvent=taskId=>listener=>{
  const local=original.onDynamicStreamEvent(taskId)(listener);
  let row=retained.get(taskId);
  if(!row){
   // This is the same original event mapper used by replayable Task consumers.
   // Observe before input; the native producer replays committed facts on ACK.
   row={count:0,subscription:original.onDynamicTaskEvent({taskId,workspacePath:workspace,deliveryKind:'replayable'})(()=>{})};
   retained.set(taskId,row);
  }
  row.count++;
  return {dispose(){local.dispose();if(--row.count===0){row.subscription.dispose();retained.delete(taskId);}}};
 };
 // Keep the original disposal order; ownership of the native actor remains
 // with the server even when this Node service connection is released.
 service.disposeAll=()=>{for(const row of retained.values())row.subscription.dispose();retained.clear();original.disposeAll();};
 // 合同钉死：host 侧任何 task service 解析结果都必须带 workspace 事件方法。
 // 原 adapter 始终定义 onDynamicWorkspaceEvent，但未来若缺失，renderer 与
 // window controller 的 typeof 守卫会把它降级成空订阅；这里补一个 no-op Event，
 // 让「方法缺失」不再以 onDynamicWorkspaceEvent(...) is not a function 的形式炸出来。
 if(typeof service.onDynamicWorkspaceEvent!=="function")service.onDynamicWorkspaceEvent=()=>()=>({dispose(){}});
 return {service,syncer};
}
