// Original Electron ports + Gloom services + real stdio server through the owner.
import assert from 'node:assert/strict'
import {setTimeout as delay} from 'node:timers/promises'
import {readFileSync} from 'node:fs'
import {bindPluginUiDelivery} from '../backend/natsum-electron/plugin-ui-delivery.mjs'
import {randomUUID} from 'node:crypto'
import {createNatsumElectronOwnerTransport} from '../backend/natsum-electron/owner-transport.mjs'
import {createNatsumElectronHostPorts} from '../backend/natsum-electron/host-ports.mjs'
import {createNatsumElectronServiceRegistry,getNatsumElectronRegistryPorts} from '../backend/natsum-electron/service-registry.mjs'

const {owner:context,kernel,sid,trace}=JSON.parse(readFileSync(0,'utf8'))
const owner=createNatsumElectronOwnerTransport(context)
const {workspace,profile}=owner.context
const ports=getNatsumElectronRegistryPorts(createNatsumElectronServiceRegistry({request:owner.request,workspace,executor:()=>kernel}))
const renderer=getNatsumElectronRegistryPorts(createNatsumElectronServiceRegistry({workspace,executor:()=>kernel,
  request:(action,body,signal)=>fetch(context.origin+'/v1/natsum/'+action,{method:'POST',signal,
    headers:{Origin:context.origin,'X-Natsum-Intent':'1','Content-Type':'application/json'},body:JSON.stringify(body)})}))
const requestPrivate=(...args)=>owner.requestPrivate(...args)
const host=createNatsumElectronHostPorts({registry:ports.services,agent:ports.services.agent,workspace,profile,
  models:{getView:()=>requestPrivate('modelSelection.getView',[])},requestPrivate,
  readAccount:()=>requestPrivate('account.getIdentity',[])})
let init=0
const {genUi,pluginUiBridge:bridge,pluginUiAppTools:apps}=host.attachSandbox(async p=>{
  assert.match(p.html,/SDK resource panel/)
  return {instance:p.instance,sandboxId:'sdk-panel',initId:++init,partition:'test',shellUrl:'fixture://sdk'}
})
const agent=renderer.services.agent
const ui=bindPluginUiDelivery(bridge,agent)
const uri='fixture://documents/a'
try{
  const surfaces=await ui.listSurfaces({workspacePath:workspace})
  const entry=surfaces.find(item=>item.resourceUri==='ui://e2e-mcp-viewer/resources.html')
  assert.ok(entry,JSON.stringify(surfaces))
  const {pluginId,server:serverName,resourceUri}=entry
  const scope={workspacePath:workspace,sessionId:sid,pluginId,serverName}
  const scopeId='surface:resources'
  const handle=await ui.prepareSandbox({...scope,scopeId,resourceUri,ownerWebContentsId:1})
  const target={...scope,instance:handle.instance}
  const live={...target,scopeId:handle.instance.token,generation:handle.instance.generation}
  const frames=[],peerFrames=[],peer=ports.services.agent
  const other=peer.onDynamicConversationFrame({workspacePath:workspace})(frame=>peerFrames.push(frame))
  const otherSub=await peer.subscribeConversationV4({workspacePath:workspace,sessionId:sid})
  const events=agent.onDynamicConversationFrame({workspacePath:workspace})(frame=>frames.push(frame))
  const subscription=await agent.subscribeConversationV4({workspacePath:workspace,sessionId:sid})
  const ownedFrames=()=>frames.filter(f=>f.subscriptionId===subscription.ack.subscriptionId)
  const waitFor=async (read,label)=>{
    for(let i=0;i<520;i++){
      const value=read()
      if(value)return value
      await delay(25)
    }
    assert.fail('Missing '+label+' in '+ownedFrames().map(f=>f.frame?.payload?.kind).join(','))
  }
  await waitFor(()=>ownedFrames().find(f=>f.deliveryKind==='initial'),'initial conversation')
  await waitFor(()=>peerFrames.find(f=>f.subscriptionId===otherSub.ack.subscriptionId&&f.deliveryKind==='initial'),'peer initial conversation')
  const deltas=()=>ownedFrames().flatMap(f=>f.frame?.payload?.deltas??[]).filter(delta=>delta.op.startsWith('pluginUi.'))
  await agent.validateMcpUiInstance(target)
  await assert.rejects(peer.validateMcpUiInstance({...target,bindNatsumRenderer:true}),{code:'sandbox_mismatch'})
  const listing=await ui.listResources(target)
  assert.ok(listing.resources.some(x=>x.uri===uri),JSON.stringify(listing))
  const next=listing.nextCursor?await ui.listResources({...target,cursor:listing.nextCursor}):listing
  assert.ok(next.resources.some(x=>x.uri==='fixture://documents/b'),JSON.stringify(listing))
  const templates=await ui.listResourceTemplates(target)
  assert.equal(templates.resourceTemplates[0].uriTemplate,'fixture://documents/{id}')
  await assert.rejects(ui.subscribeResource({...live,scopeId,uri}))
  await ui.subscribeResource({...live,uri})
  const resource=await ui.readResource({...target,uri})
  assert.equal(resource.contents[0].text,'private workspace sample')
  const change=await waitFor(()=>deltas().find(d=>d.op==='pluginUi.resourceUpdated'),'resource update')
  assert.equal(change.uri,uri)
  assert.equal(change.subscribers[0].scopeId,live.scopeId)
  await waitFor(()=>deltas().find(d=>d.op==='pluginUi.resourceListChanged'),'resource list change')
  await ui.unsubscribeResource({...live,uri})
  await ui.readResource({...target,uri})
  const hasEvent=kind=>readFileSync(trace,'utf8').trim().split('\n').map(line=>JSON.parse(line)).some(event=>event[0]===kind)
  const callId=randomUUID()
  const waiting=ui.callTool({...target,callId,toolName:'wait_for_cancel',arguments:{}})
  waiting.catch(()=>{})
  await waitFor(()=>hasEvent('started'),'SDK tool')
  assert.equal(await ui.recycleInstance(target),false)
  assert.equal((await ui.cancelToolCall({...target,callId})).cancelled,true)
  await assert.rejects(waiting)
  await waitFor(()=>hasEvent('cancelled'),'SDK cancellation')
  const tools=[{name:'summarize_view',description:'Read the selected fixture item',inputSchema:{
    type:'object',properties:{key:{type:'string'}}},annotations:{readOnlyHint:true}}]
  await assert.rejects(apps.registerAppTools({...live,generation:live.generation+1,tools}))
  const registration=await apps.registerAppTools({...live,tools})
  assert.equal(registration.tools[0].name,tools[0].name)
  const missing={...live,callId:'unknown'}
  assert.deepEqual(await apps.claimAppToolCall(missing),{accepted:false})
  assert.deepEqual(await apps.resolveAppToolCall({...missing,error:{message:'missing'}}),{accepted:false})
  if(kernel==='zcode'){
    const ack=await ui.sendNatsumFollowUp({workspacePath:workspace,sessionId:sid,sandboxId:handle.sandboxId,
      initId:handle.initId,requestId:randomUUID(),text:'Read the selected item from this fixture.'})
    assert.equal(ack.status,'accepted')
    const request=await waitFor(()=>deltas().find(d=>d.op==='pluginUi.appToolCall'&&d.toolName==='summarize_view'),'page tool')
    assert.equal(request.arguments.key,'selection')
    const command={...live,callId:request.callId}
    const result={content:[{type:'text',text:'SDK-SUMMARY-OK'}]}
    assert.deepEqual(await apps.resolveAppToolCall({...command,result}),{accepted:false})
    assert.deepEqual(await apps.claimAppToolCall(command),{accepted:true})
    assert.deepEqual(await apps.claimAppToolCall(command),{accepted:true})
    assert.deepEqual(await apps.resolveAppToolCall({...command,result}),{accepted:true})
    assert.deepEqual(await apps.resolveAppToolCall({...command,result}),{accepted:false})
    assert.deepEqual(await apps.claimAppToolCall(command),{accepted:false})
  }
  assert.deepEqual(await apps.unregisterAppTools(live),{removed:1})
  assert.deepEqual(await apps.unregisterAppTools(live),{removed:0})
  assert.equal(deltas().filter(d=>d.op==='pluginUi.resourceUpdated').length,1)
  await ui.closeInstance(target)
  await assert.rejects(ui.readResource({...target,uri}))
  await assert.rejects(apps.registerAppTools({...live,tools}))
  await agent.unsubscribeConversationV4({workspacePath:workspace,sessionId:sid,subscriptionId:subscription.ack.subscriptionId})
  assert.equal(peerFrames.flatMap(f=>f.frame?.payload?.deltas??[]).filter(d=>d.op.startsWith('pluginUi.')).length,0)
  await peer.unsubscribeConversationV4({workspacePath:workspace,sessionId:sid,subscriptionId:otherSub.ack.subscriptionId})
  events.dispose()
  other.dispose()
  console.log(JSON.stringify({listing:listing.resources.length,tools:registration.tools}))
}finally{genUi.dispose();host.dispose();ports.dispose();renderer.dispose()}
