// The Electron sandbox is opened on the private Host channel. The page's V4
// conversation subscription lives on the renderer's own workspace attachment.
export function bindPluginUiDelivery(bridge, agent){
 return new Proxy(bridge,{get(target,key,receiver){
  if(key!=='prepareSandbox')return Reflect.get(target,key,receiver)
  return async params=>{
   const handle=await target.prepareSandbox(params)
   const {workspacePath,workspaceIdentity,sessionId,pluginId,serverName}=params
   const scope={workspacePath,workspaceIdentity,sessionId,pluginId,serverName,instance:handle.instance}
   try{
    await agent.validateMcpUiInstance({...scope,bindNatsumRenderer:true})
    return handle
   }catch(error){
    await target.closeInstance(scope).catch(()=>{})
    throw error
   }
  }
 }})
}
