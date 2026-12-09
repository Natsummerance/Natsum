import {test} from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,rm,stat} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createNatsumProviderServices,getNatsumProviderHostPorts} from '../backend/natsum-core/src/providers.mjs';

test('original Registry persists provider/model CRUD, emits changes, resolves frozen execution config without metadata network',async()=>{
 const profile=await mkdtemp(join(tmpdir(),'natsum-provider-registry-'));let owner;
 const originalFetch=globalThis.fetch;let external=0;globalThis.fetch=async()=>{external++;throw Error('Network is forbidden in metadata/CRUD validation');};
 const calls=[];let selection;
 try{
  owner=await createNatsumProviderServices({profile,workspace:profile,request:async(name,body)=>{
   if(name==='settings')return Response.json({value:{values:{'gloom.nativeModelSelection':selection}}});
   assert.equal(name,'modelText');calls.push(body);return Response.json({value:{text:'OK'}});
  }});
  const settings=owner.providerSettings,initial=await settings.getView();
  const ports=getNatsumProviderHostPorts(owner);assert.equal(ports.runtime.providerSettings,settings);assert.equal(ports.modelSelection,ports.runtime.modelSelection);assert.equal(ports.personalConfigFilePath,join(profile,'providers.json'));
  assert(initial.providerTemplates.length>0);assert(!initial.providerTemplates.some(row=>row.templateId.startsWith('gloom')));assert.equal(initial.providers.length,0);
  for(const name of ['getView','refresh','createPersonalProvider','resolveModelConfig','savePersonalProviderOverlay','deletePersonalProvider','reorderPersonalProviders','reorderPersonalModels','addPersonalModel','renamePersonalModel','deletePersonalModel','savePersonalModelDraft','setPersonalModelEnabled','testModelConnectivity','onDidChange'])assert.equal(typeof settings[name],'function',name);
  const changes=[];const listen=settings.onDidChange(view=>changes.push(view.revision));
  const created=await settings.createPersonalProvider({templateId:'openai',providerName:'Synthetic provider',initialConfig:{access:{type:'api-key',apiKey:'synthetic-key-not-real'},api:{type:'openai-chat-completions',baseUrl:'http://127.0.0.1:9/v1'}}});
  const id=created.providerId;
  await settings.addPersonalModel(id,'fixture-model',{});
  let route=await owner.providerRuntime.resolveRoute({providerId:id,modelId:'fixture-model'});
  assert((await ports.personalRepository.read()).providers.keys().includes(id),'private provisioning ports use the actual original runtime repository');
  assert.equal(route.providerConfig.access.apiKey,'synthetic-key-not-real');assert.equal(route.providerConfig.api.baseUrl,'http://127.0.0.1:9/v1');assert(route.modelConfig.properties.contextWindow>0);assert(route.modelConfig.optionSpecs.maxOutputTokens.map);
  const frozen=structuredClone(route);
  await settings.savePersonalProviderOverlay(id,{access:route.providerConfig.access,api:{...route.providerConfig.api,baseUrl:'http://127.0.0.1:10/v1'}},{providerName:'Renamed synthetic provider'});
  route=await owner.providerRuntime.resolveRoute({providerId:id,modelId:'fixture-model'});assert.equal(route.providerConfig.api.baseUrl,'http://127.0.0.1:10/v1');assert.equal(frozen.providerConfig.api.baseUrl,'http://127.0.0.1:9/v1');
  await settings.renamePersonalModel(id,'fixture-model','renamed-model');
  await assert.rejects(owner.providerRuntime.resolveRoute({providerId:id,modelId:'fixture-model'}));
  const resolved=await settings.resolveModelConfig({providerId:id,modelId:'renamed-model'});assert.equal(resolved.issues.length,0);
  const refreshed=await settings.refresh('synthetic-contract');
  await settings.savePersonalModelDraft({providerId:id,originalModelId:'renamed-model',nextModelId:'renamed-model',personalConfig:{},useRecommendedConfig:true,basedOnRevision:refreshed.revision});
  await settings.reorderPersonalProviders([id]);await settings.reorderPersonalModels(id,['renamed-model']);
  await settings.setPersonalModelEnabled(id,'renamed-model',false);assert(!(await owner.providerRuntime.listRoutes()).some(row=>row.modelId==='renamed-model'));
  const unavailable=await settings.testModelConnectivity({workspacePath:profile,providerId:id,modelId:'renamed-model'});assert.equal(unavailable.success,false);assert.equal(calls.length,0);
  await settings.setPersonalModelEnabled(id,'renamed-model',true);
  selection={providerId:id,modelId:'renamed-model',options:{reasoningLevel:'enabled'}};
  assert.equal((await settings.testModelConnectivity({workspacePath:profile,providerId:id,modelId:'renamed-model'})).success,true);
  assert.equal(calls.length,1);assert.deepEqual(calls[0].selection,selection);assert.equal(calls[0].querySource,'model_connectivity');
  selection=undefined;
  assert.equal((await settings.testModelConnectivity({workspacePath:profile,providerId:id,modelId:'renamed-model'})).success,true);
  assert(!('options' in calls[1].selection),'formal execution chooses enabled thinking default; no forced first/disabled value');
  assert.equal(external,0);assert(changes.some(revision=>revision>initial.revision));listen.dispose();
  assert.equal((await stat(join(profile,'providers.json'))).mode&0o077,0);
  owner.dispose();owner=await createNatsumProviderServices({profile,workspace:profile,request:async()=>{throw Error('no connectivity call on restart');}});
  assert((await owner.providerRuntime.listRoutes()).some(row=>row.providerId===id&&row.modelId==='renamed-model'));
  await owner.providerSettings.deletePersonalModel(id,'renamed-model');await assert.rejects(owner.providerRuntime.resolveRoute({providerId:id,modelId:'renamed-model'}));
  await owner.providerSettings.deletePersonalProvider(id);assert.equal((await owner.providerSettings.getView()).providers.length,0);
 }finally{owner?.dispose();globalThis.fetch=originalFetch;await rm(profile,{recursive:true,force:true});}
});

test('original CEL option maps preserve protocol fields and frozen effective values',async()=>{
 const profile=await mkdtemp(join(tmpdir(),'natsum-provider-maps-'));let owner;
 try{
  owner=await createNatsumProviderServices({profile,workspace:profile,request:async()=>{throw Error('no model requests');}});
  const specs={reasoningLevel:{map:'{"reasoning_effort": reasoningLevel}'},maxOutputTokens:{map:'{"max_completion_tokens": maxOutputTokens}'}};
  const body={model:'fixture-model',messages:[{role:'user',content:'Synthetic input'}],stream:true};
  const mapped=await owner.providerRuntime.mapRequest({specs,values:{reasoningLevel:'high',maxOutputTokens:2048},body});
  assert.deepEqual(JSON.parse(JSON.stringify(mapped)),{...body,reasoning_effort:'high',max_completion_tokens:2048});assert(!('reasoning_effort' in body));
  await assert.rejects(owner.providerRuntime.mapRequest({specs:{...specs,reasoningLevel:{map:'process.exit()'}},values:{reasoningLevel:'high',maxOutputTokens:1},body}));
 }finally{owner?.dispose();await rm(profile,{recursive:true,force:true});}
});
