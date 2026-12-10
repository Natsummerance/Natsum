// Real original stores/runtime/transaction + original lane coordinator. All
// credentials and connection producers are synthetic; no remote host is opened.
import {test,after} from 'node:test';
import assert from 'node:assert/strict';
import {Worker} from 'node:worker_threads';
import {mkdtemp,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {createRequire} from 'node:module';
import {pathToFileURL,fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
const root=fileURLToPath(new URL('..',import.meta.url)),temporary=await mkdtemp(join(tmpdir(),'natsum-provisioning-'));
after(()=>rm(temporary,{recursive:true,force:true}));
const require=createRequire(new URL('../frontend/gloom-app/package.json',import.meta.url)),originalPorts=join(temporary,'original-fixture-ports.mjs');
const source=path=>JSON.stringify(resolve(root,'frontend/gloom-app/packages',path));
await require('esbuild').build({stdin:{contents:[
 `export{createSettingService}from${source('services/src/setting/settingService.ts')};`,
 `export{createObservableSettingService}from${source('services/src/setting/observableSettingService.ts')};`,
 `export{createCredentialService}from${source('services/src/credential/credentialService.ts')};`,
 `export{createSystemCredentialCipher}from${source('shared/src/credential-security/systemCredentialCipher.ts')};`,
 `export{setDataBaseDir,getCredentialsFilePath}from${source('services/src/paths.ts')};`,
 `export{Emitter}from${source('rpc/src/index.ts')};`,
 ].join('\n'),resolveDir:root,loader:'ts'},outfile:originalPorts,bundle:true,platform:'node',format:'esm',target:'node24',external:['*.node'],
 banner:{js:'import{createRequire as fixtureRequire}from"node:module";const require=fixtureRequire(import.meta.url);'},plugins:[{name:'forbid-keyring',setup(build){
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:'forbidden',namespace:'fixture'}));build.onLoad({filter:/.*/,namespace:'fixture'},()=>({contents:'export class Entry{constructor(){throw Error("No user keyring access is allowed")}}',loader:'js'}));
 }}]});

async function actor(name){
 const worker=new Worker(new URL('./provider-provisioning-worker.mjs',import.meta.url),{workerData:{profile:join(temporary,name),originalPorts:pathToFileURL(originalPorts).href}}),pending=new Map();let sequence=0,target;
 const ready=new Promise((resolve,reject)=>{
  worker.on('message',async message=>{
   if(message.ready){resolve();return;}
   if(message.targetCall){try{worker.postMessage({targetResult:message.targetCall,value:await target(message.envelope)});}catch(error){worker.postMessage({targetResult:message.targetCall,error:error.message});}return;}
   const request=pending.get(message.id);if(!request)return;pending.delete(message.id);clearTimeout(request.timeout);
   message.error?request.reject(Object.assign(Error(message.error.message),{code:message.error.code})):request.resolve(message.value);
  });worker.once('error',reject);
 });await ready;
 const call=(op,...args)=>new Promise((resolve,reject)=>{const id=++sequence;const timeout=setTimeout(()=>{pending.delete(id);reject(Error('Owned provisioning fixture timed out: '+op));},5000);pending.set(id,{resolve,reject,timeout});worker.postMessage({id,op,args});});
 return {call,setTarget(handler){target=handler;},async close(){await call('close');await worker.terminate();}};
}
async function until(read,predicate,message){const end=Date.now()+5000;while(Date.now()<end){const value=await read();if(predicate(value))return value;await delay(10);}assert.fail(message);}
async function seed(actor){
 const created=await actor.call('provider','createPersonalProvider',{templateId:'openai',providerName:'Synthetic transferable provider',initialConfig:{access:{type:'api-key',apiKey:'synthetic-api-key'},api:{type:'openai-chat-completions',baseUrl:'http://127.0.0.1:9/v1'}}});
 await actor.call('provider','addPersonalModel',created.providerId,'synthetic-model',{});return created.providerId;
}

test('original source/target use the same real stores, filter unrelated secrets, persist idempotently and roll back failed commits',async()=>{
 const sourceOwner=await actor('source-transaction'),targetOwner=await actor('target-transaction');
 try{
  const id=await seed(sourceOwner);
  await sourceOwner.call('credentials','save','oauth:active_provider','gloom');
  await sourceOwner.call('credentials','save','fixture:unrelated','synthetic-unrelated-secret');
  const envelope=await sourceOwner.call('source','synthetic-sync-1');
  assert(!JSON.stringify(envelope).includes('synthetic-unrelated-secret'));assert(envelope.credentials.some(row=>row.key==='oauth:active_provider'));
  const result=await targetOwner.call('apply',envelope);assert.equal(result.status,'applied');assert.equal(result.personalProviderCount,1);
  const routes=await targetOwner.call('routes');assert(routes.some(row=>row.providerId===id&&row.modelId==='synthetic-model'&&row.providerConfig.access.apiKey==='synthetic-api-key'));
  assert.equal((await targetOwner.call('apply',envelope)).status,'already-applied');
  await sourceOwner.call('provider','addPersonalModel',id,'second-model',{});
  await targetOwner.call('fault');const failure=await targetOwner.call('apply',await sourceOwner.call('source','synthetic-sync-2'));
  assert.equal(failure.status,'failed');assert.equal(failure.rolledBack,true);assert(!(await targetOwner.call('routes')).some(row=>row.modelId==='second-model'));
  assert.equal((await targetOwner.call('credentials','load','oauth:active_provider')),'gloom');
 }finally{await sourceOwner.close();await targetOwner.close();}
});

test('synthetic connection events bind original coordinator/status/retry and personal edits propagate until disconnect',async()=>{
 const sourceOwner=await actor('source-lane'),targetOwner=await actor('target-lane');let transfers=0;
 try{
  sourceOwner.setTarget(async envelope=>{transfers++;return targetOwner.call('apply',envelope);});
  const id=await seed(sourceOwner);assert.equal((await sourceOwner.call('status')).lane,'none');
  await sourceOwner.call('online',true);
  const status=await until(()=>sourceOwner.call('status'),value=>value.lane==='present'&&value.lastResult?.outcome==='success','original online lane must finish');assert.equal(status.running,false);
  assert((await targetOwner.call('routes')).some(row=>row.modelId==='synthetic-model'));
  await sourceOwner.call('provider','addPersonalModel',id,'automatically-transferred',{});
  await until(()=>targetOwner.call('routes'),rows=>rows.some(row=>row.modelId==='automatically-transferred'),'real personal commit must request original coordinator sync');
  assert.equal((await sourceOwner.call('retry')).lastResult.outcome,'success');
  await sourceOwner.call('online',false);await until(()=>sourceOwner.call('status'),value=>value.lane==='none','offline registration must detach');
  const before=transfers;await sourceOwner.call('provider','addPersonalModel',id,'offline-only',{});await delay(30);assert.equal(transfers,before);assert(!(await targetOwner.call('routes')).some(row=>row.modelId==='offline-only'));
 }finally{await sourceOwner.close();await targetOwner.close();}
});
