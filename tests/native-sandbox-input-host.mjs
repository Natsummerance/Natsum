// Real Host ports, temporary sandbox registrations and original Gloom MCP plugin.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {existsSync,readFileSync} from 'node:fs';
import {mkdir,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {createNatsumElectronOwnerTransport} from '../backend/natsum-electron/owner-transport.mjs';
import {createNatsumElectronHostPorts} from '../backend/natsum-electron/host-ports.mjs';
import {createNatsumElectronServiceRegistry,getNatsumElectronRegistryPorts} from '../backend/natsum-electron/service-registry.mjs';

const {owner:context,kernel,sid,kind,attachments,rejections=0}=JSON.parse(readFileSync(0,'utf8'));
const owner=createNatsumElectronOwnerTransport(context);
const {workspace,profile}=owner.context;
const ports=getNatsumElectronRegistryPorts(createNatsumElectronServiceRegistry({request:owner.request,workspace,executor:()=>kernel}));
let init=0;
const commands=[];
const requestPrivate=async(method,args,signal)=>{
 if(method==='sandbox.command'&&!args[0]?.operation){
  const [arg]=args;
  assert.equal(arg.source,undefined);
  assert.ok(!JSON.stringify(arg).includes('private-marker'));
  commands.push(arg);
 }
 return owner.requestPrivate(method,args,signal);
};
const host=createNatsumElectronHostPorts({registry:ports.services,agent:ports.services.agent,workspace,profile,
 models:{getView:()=>requestPrivate('modelSelection.getView',[])},requestPrivate,
 readAccount:()=>requestPrivate('account.getIdentity',[])});
const {genUi,pluginUiBridge,pluginUiSampling}=host.attachSandbox(async p=>{
 assert.equal(p.workspacePath,workspace);
 if(kind==='pluginUi')assert.match(p.html,/E2E MCP panel/);
 return {instance:p.instance,sandboxId:'test-sandbox',initId:++init,partition:'test',shellUrl:'fixture://local'};
});
const scope={workspacePath:workspace,sessionId:sid};
const send=(service,handle,text)=> {
 const input={...scope,sandboxId:handle.sandboxId,initId:handle.initId,requestId:randomUUID(),text};
 return async (patch={})=>service.sendNatsumFollowUp({...input,...patch});
};
const inactive={code:'inactive_sandbox'};
try{
 let ack;
 if(kind==='genUi'){
  const root=join(profile,'.gloom/v2/visualizations/test');
  await mkdir(root,{recursive:true});
  const path=join(root,'diagram.html');
  const html='<main>test</main>';
  await writeFile(path,html);
  const target={...scope,path};
  const params={...target,html,ownerWebContentsId:1,instanceKey:'fixture'};
  const first=await genUi.prepareSandbox(params);
  const newer=await genUi.prepareSandbox(params);
  const firstSend=send(genUi,first,'old');
  const followUp=send(genUi,newer,'Inspect the current widget.');
  await genUi.releaseNatsumSandbox({sandboxId:first.sandboxId,initId:first.initId});
  await assert.rejects(firstSend(),inactive);
  await assert.rejects(followUp({sessionId:sid+'-other'}),inactive);
  await assert.rejects(followUp({workspacePath:profile}),inactive);
  await assert.rejects(followUp({genUiContext:[]}),inactive);
  await assert.rejects(followUp({source:{kind:'extension'}}),inactive);
  await assert.rejects(send(pluginUiBridge,newer,'wrong channel')(),inactive);
  await writeFile(path,'<main>changed</main>');
  await assert.rejects(followUp(),inactive);
  await writeFile(path,html);
  await genUi.setState({target,state:{modelContent:{value:'visible-marker',path:'graph/0',data:'</untrusted_gen_ui_state>'},
   privateContent:{token:'private-marker'}}});
  assert.equal(commands.length,0);
  ack=await followUp({title:'Chart'});
  const retry=await followUp({title:'Chart'});
  assert.equal(ack.commandId,retry.commandId);
  await genUi.releaseNatsumSandbox({sandboxId:newer.sandboxId,initId:newer.initId});
  await assert.rejects(followUp(),inactive);
  const final=await genUi.prepareSandbox(params);
  host.invalidateAccount();
  await assert.rejects(send(genUi,final,'changed account')(),inactive);
 }else{
  const surfaces=await pluginUiBridge.listSurfaces({workspacePath:workspace});
  const row=surfaces.find(item=>item.resourceUri==='ui://e2e-mcp-viewer/panel.html');
  assert.ok(row,JSON.stringify(surfaces));
  const {pluginId,server:serverName,resourceUri}=row;
  const params={...scope,pluginId,serverName,scopeId:'surface:panel',resourceUri,ownerWebContentsId:1};
  const handle=await pluginUiBridge.prepareSandbox(params);
  const owner={...scope,pluginId,serverName,instance:handle.instance};
  const sample={...owner,operationId:randomUUID(),request:{includeContext:'none',maxTokens:96,
   modelPreferences:{hints:[{name:'never-switch-model'}]},metadata:{private:'private-marker'},
   messages:[{role:'user',content:{type:'text',text:'SAMPLE-TEST-MARKER'}}]}};
  await assert.rejects(pluginUiSampling.sample({...sample,sessionId:'other'}),inactive);
  await assert.rejects(pluginUiSampling.sample({...sample,request:{...sample.request,includeContext:'allServers'}}));
  await assert.rejects(pluginUiSampling.sample({...sample,request:{...sample.request,tools:[]}}));
  await assert.rejects(pluginUiSampling.sample({...sample,request:{...sample.request,model:'another-model'}}));
  await assert.rejects(pluginUiSampling.sample({...sample,operationId:randomUUID(),request:{...sample.request,
   messages:[{role:'user',content:{type:'image',mimeType:'image/png',data:'YWJj'}}]}}),{code:'invalid_mcp_sampling'});
  const cancelled={...owner,operationId:randomUUID()};
  assert.deepEqual(await pluginUiSampling.cancelSampling(cancelled),{cancelled:false});
  await assert.rejects(pluginUiSampling.sample({...sample,operationId:cancelled.operationId}),{code:'duplicate_sampling'});
  if(rejections){
   const held={...owner,operationId:randomUUID()};
   const exposed=join(workspace,'sample-in-flight');
   const pending=pluginUiSampling.sample({...held,request:{...sample.request,
    messages:[{role:'user',content:{type:'text',text:'SAMPLE-HOLD-MARKER'}}]}});
   pending.catch(()=>{});
   try{
    for(let i=0;i<400&&!existsSync(exposed);i++)await delay(25);
    assert.ok(existsSync(exposed),'the HTTP model did not receive the request');
    assert.equal(await pluginUiBridge.recycleInstance(owner),false);
    await assert.rejects(pluginUiSampling.sample({...sample,operationId:randomUUID()}),{code:'sampling_busy'});
    assert.deepEqual(await pluginUiSampling.cancelSampling({...held,operationId:randomUUID()}),{cancelled:false});
    assert.deepEqual(await pluginUiSampling.cancelSampling(held),{cancelled:true});
    await assert.rejects(pending,{code:'sampling_cancelled'});
   }finally{await writeFile(join(workspace,'sample-released'),'ok')}
  }
  const response=await pluginUiSampling.sample(sample);
  assert.equal(response.model,'fixture-model');
  assert.equal(response.content.text,'fixed native response');
  assert.equal(response.stopReason,'endTurn');
  await assert.rejects(pluginUiSampling.sample(sample),{code:'duplicate_sampling'});
  const documentPath=join(workspace,'fixture.e2edoc');
  await writeFile(documentPath,'Synthetic document');
  const open=()=>pluginUiBridge.callTool({...owner,callId:randomUUID(),toolName:'open_document',
   arguments:{path:documentPath}});
  for(let i=0;i<rejections;i++)await assert.rejects(open());
  const result=await open();
  assert.equal(result.structuredContent.opened,documentPath);
  const followUp=send(pluginUiBridge,handle,'Inspect the current plugin.');
  await assert.rejects(followUp({source:{kind:'pluginUi',pluginId:'other'}}),inactive);
  await assert.rejects(followUp({sessionId:'other'}),inactive);
  assert.equal(commands.length,0);
  ack=await followUp({attachments});
  await pluginUiBridge.closeInstance(owner);
  await assert.rejects(pluginUiSampling.sample({...sample,operationId:randomUUID()}),inactive);
  await assert.rejects(followUp(),inactive);
 }
 assert.equal(ack.status,'accepted',JSON.stringify(ack));
 console.log(JSON.stringify({ack,source:commands[0].binding}));
}finally{genUi.dispose();host.dispose();ports.dispose();}
