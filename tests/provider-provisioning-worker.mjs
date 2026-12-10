// Separate threads preserve each original factory's process-local path owner.
import {parentPort,workerData} from 'node:worker_threads';
import {mkdir,writeFile} from 'node:fs/promises';
import {join,dirname} from 'node:path';
import {randomUUID} from 'node:crypto';
import {createNatsumProviderServices} from '../backend/natsum-core/src/providers.mjs';
import {createNatsumProviderProvisioning} from '../backend/natsum-core/src/provider-provisioning.mjs';
console.log=()=>{};console.info=()=>{};console.debug=()=>{};
process.env.HOME=workerData.profile;process.env.GLOOM_DESKTOP_HOME_DIR=workerData.profile;
const original=await import(workerData.originalPorts);
original.setDataBaseDir(workerData.profile);
const file=original.getCredentialsFilePath(),key=join(dirname(file),'fixture-secret');
await mkdir(dirname(file),{recursive:true,mode:0o700});await writeFile(key,randomUUID(),{mode:0o600});
const cipher=original.createSystemCredentialCipher({filePath:file,env:{GLOOM_CREDENTIAL_SECRET_FILE:key}});
const credentials=original.createCredentialService({cipherProvider:cipher}),settings=original.createObservableSettingService(original.createSettingService());
const providers=await createNatsumProviderServices({profile:workerData.profile,workspace:workerData.profile,request:async()=>{throw Error('No model/network request is allowed');}});
let fault=false;
const transactions={loadMany:credentials.loadMany.bind(credentials),async updateMany(...args){const result=await credentials.updateMany(...args);if(fault&&result){fault=false;throw Error('synthetic failure after credential commit');}return result;}};
const owner=createNatsumProviderProvisioning({profile:workerData.profile,providerServices:providers,
 hostPorts:{settingService:settings,credentialTransactionService:transactions,credentialCipherProvider:cipher,credentialFilePath:file},onError:()=>{}});
let online=false;const changes=new original.Emitter(),pending=new Map();
const connection={services:{providerProvisioningTargetService:{apply(envelope){const id=randomUUID();return new Promise((resolve,reject)=>{pending.set(id,{resolve,reject});parentPort.postMessage({targetCall:id,envelope});});}}}};
owner.bindConnections({directory:{snapshot:async()=>({profiles:[]})},manager:{listStates:()=>[],onDidChangeState:()=>({dispose(){}})},
 directRegistry:{listConnections:()=>online?[{sourceServerId:'synthetic-target',target:{kind:'server',url:'http://127.0.0.1:9',serverId:'synthetic-target'},state:'online'}]:[],getOnlineSource:()=>online?connection:undefined},onDidChangeDirectConnections:changes.event});
parentPort.on('message',async message=>{
 if(message.targetResult){const job=pending.get(message.targetResult);pending.delete(message.targetResult);if(message.error)job.reject(Error(message.error));else job.resolve(message.value);return;}
 try{
  const {op,args=[]}=message;let value;
  if(op==='provider')value=await providers.providerSettings[args[0]](...args.slice(1));
  else if(op==='routes')value=await providers.providerRuntime.listRoutes();
  else if(op==='source')value=await owner.source.read(args[0]);
  else if(op==='apply')value=await owner.target.apply(args[0]);
  else if(op==='credentials')value=await credentials[args[0]](...args.slice(1));
  else if(op==='settings')value=await settings[args[0]](...args.slice(1));
  else if(op==='fault')fault=true;
  else if(op==='online'){online=args[0];changes.fire();}
  else if(op==='status')value=await owner.services.providerProvisioningStatus.getStatus({sourceServerId:'synthetic-target',waitForIdle:true});
  else if(op==='retry')value=await owner.services.providerProvisioningStatus.retry({sourceServerId:'synthetic-target'});
  else if(op==='close'){owner.dispose();providers.dispose();changes.dispose();}
  else throw Error('Unknown isolated fixture operation');
  parentPort.postMessage({id:message.id,value});
 }catch(error){parentPort.postMessage({id:message.id,error:{message:error.message,code:error.code}});}
});
parentPort.postMessage({ready:true});
