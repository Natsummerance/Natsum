// Keep the original factories and their complete method/event contracts.
import {join,dirname} from 'node:path';
import {randomBytes} from 'node:crypto';
import {mkdir,writeFile,lstat} from 'node:fs/promises';
import {createOnboardingRecordService,createBroadcastService,createSkillSyncService,createMcpSyncService,createPluginSyncService,createUserConfigSyncService,createDeviceSyncStateService,createSettingsSyncService,createLocalPromptAttachmentTransferService,createMediaPreviewService,createSourceServerWorkspaceService,setDataBaseDir,appSettingsPatchSchema,appSettingsSchema} from './upstream-local-extra.mjs';
import {callElectronPrivateSetting} from '../../natsum-electron/private-setting-ports.mjs';
import {runtimeState,localCall} from './local-dispatch.mjs';
import {createCredentialService,scopeCredentialServiceForRpc,createSystemCredentialCipher,getCredentialsFilePath} from './upstream-local-extra.mjs';
const hostPorts=new WeakMap();
export const getOriginalLocalHostPorts=services=>hostPorts.get(services);
import {createPluginsService} from './upstream-local-extra.mjs';
import {createObservableSettingService,createSettingServiceWithMigrations,withAtomicFileLock,atomicWritePrivateTextFile,USER_INSTRUCTIONS_MAX_BYTES} from './upstream-local-extra.mjs';

export function createOriginalLocalServices({profile,workspace,fileService,readProjectTree}){
 setDataBaseDir(profile);
 const value=async(name,body)=>(await(await localCall(name,body)).json()).value;
 const agent=(method,params)=>value('gloom',{service:'agent',method,args:[params]});
 const credentialFile=getCredentialsFilePath(),secretFile=join(dirname(credentialFile),'credential-secret');
 const credentialCipherProvider=createSystemCredentialCipher({filePath:credentialFile,env:{GLOOM_CREDENTIAL_SECRET_FILE:secretFile}});
 const credential=createCredentialService({cipherProvider:credentialCipherProvider});
 let credentialReady;
 const ready=()=>credentialReady??=(async()=>{
  await mkdir(dirname(secretFile),{recursive:true,mode:0o700});
  try{await writeFile(secretFile,randomBytes(48).toString('base64url'),{flag:'wx',mode:0o600});}
  catch(error){if(error.code!=='EEXIST')throw error;}
 })();
 const credentials=Object.fromEntries(['inspectStore','recoverStore','load','save','delete'].map(method=>[method,async(...args)=>{
  await ready();return scopeCredentialServiceForRpc(credential,runtimeState.clientMode==='desktop-continuous')[method](...args);
 }]));
 let settingWrites=Promise.resolve();
 const instructionOwner=createSettingServiceWithMigrations({desktopDataDirectoryManaged:true}).service;
 let instructionWrites=Promise.resolve();
 const instructions=callback=>{
  const run=instructionWrites.then(callback,callback);instructionWrites=run.catch(()=>{});return run;
 };
 const instructionFile=join(profile,'.gloom','AGENTS.md');
 const readInstructions=async()=>{
  if(process.env.HOME!==profile)throw Error('User instructions require the owned Natsum home');
  const current=await instructionOwner.getUserInstructions();
  if(current.filePath!==instructionFile)throw Error('User instructions must belong to the Natsum profile');
  if(!await lstat(instructionFile).catch(error=>{if(error.code==='ENOENT')return null;throw error;})){
   const before=await value('settings',{}),legacy=before.values.userInstructions;
   if(typeof legacy==='string'){
    if(Buffer.byteLength(legacy,'utf8')>USER_INSTRUCTIONS_MAX_BYTES)throw Error('Legacy user instructions exceed the original size limit');
    await mkdir(dirname(instructionFile),{recursive:true,mode:0o700});
    // Other workspace workers use the same original file lock. Recheck while
    // holding it, so migration cannot replace an explicit newer save.
    await withAtomicFileLock(instructionFile,async()=>{
     if(!await lstat(instructionFile).catch(error=>{if(error.code==='ENOENT')return null;throw error;}))
      await atomicWritePrivateTextFile(instructionFile,legacy);
    });
    return instructionOwner.getUserInstructions();
   }
  }
  return current;
 };
 const settingService=createObservableSettingService({
  get:async()=>appSettingsSchema.parse(Object.fromEntries(Object.entries((await value('settings',{})).values).filter(([key])=>key.startsWith('gloom.')).map(([key,item])=>[key.slice(6),item]))),
  update:(patch,expectedAccountSettings)=>{
   const update=async()=>{
    const validated=appSettingsPatchSchema.parse(patch);const before=await value('settings',{});
    const current=Object.fromEntries(Object.entries(before.values).filter(([key])=>key.startsWith('gloom.')).map(([key,item])=>[key.slice(6),item]));
    if(Object.hasOwn(patch,'providerFamilyConnectionSelections')&&expectedAccountSettings?.providerFamilyDomainUpdatedAt===undefined)throw Error('Account connection CAS required');
    if(expectedAccountSettings){
     const expected=appSettingsPatchSchema.parse(expectedAccountSettings);
     if(current.providerFamilyDomain!==expected.providerFamilyDomain||expected.providerFamilyDomainUpdatedAt!==undefined&&(current.providerFamilyDomainUpdatedAt??0)!==expected.providerFamilyDomainUpdatedAt||JSON.stringify(current.providerFamilyConnectionSelections??{})!==JSON.stringify(expected.providerFamilyConnectionSelections??{}))throw Error('Account connection settings changed');
    }
    if(Object.hasOwn(patch,'providerFamilyConnectionSelections'))validated.providerFamilyDomainUpdatedAt=Math.max(validated.providerFamilyDomainUpdatedAt??Date.now(),(current.providerFamilyDomainUpdatedAt??0)+1);
    const clearFields=Object.entries(validated).filter(([,item])=>item===undefined).map(([key])=>'gloom.'+key);
    return value('settings',{expectedRevision:before.revision,patch:Object.fromEntries(Object.entries(validated).filter(([,item])=>item!==undefined).map(([key,item])=>['gloom.'+key,item])),...(clearFields.length?{clearFields}:{})});
   };
   const pending=settingWrites.then(update,update);settingWrites=pending.catch(()=>{});return pending;
  },
  getUserInstructions:()=>instructions(readInstructions),
  saveUserInstructions:content=>instructions(async()=>{
   if(typeof content!=='string')throw Error('User instructions must be text');
   if(process.env.HOME!==profile)throw Error('User instructions require the owned Natsum home');
   const current=await instructionOwner.getUserInstructions();
   if(current.filePath!==instructionFile)throw Error('User instructions must belong to the Natsum profile');
   return instructionOwner.saveUserInstructions(content);
  }),
  updateDataBaseDir:newDir=>instructionOwner.updateDataBaseDir(newDir),
 });
 const local={
  setting:Object.fromEntries(['get','update','getUserInstructions','saveUserInstructions','updateDataBaseDir'].map(method=>[method,settingService[method]])),
  settingsSchema:{validatePatch:patch=>Object.keys(appSettingsPatchSchema.strict().parse(patch)),
   validateClearFields:fields=>{
    if(!Array.isArray(fields)||fields.length>Object.keys(appSettingsPatchSchema.shape).length||fields.some(field=>typeof field!=='string')||new Set(fields).size!==fields.length)throw Error('Invalid settings clear fields');
    return Object.keys(appSettingsPatchSchema.strict().parse(Object.fromEntries(fields.map(field=>[field,undefined]))));
   }},
  credential:credentials,
  plugins:createPluginsService({isDesktopRuntime:true}),
  onboardingRecord:createOnboardingRecordService({loadUserId:async()=>runtimeState.account?.userId==null?null:String(runtimeState.account.userId),hasExistingLocalTask:async()=>readProjectTree().tasks.length>0}),
  // All desktop/Pocket tabs attach to this same worker, so the original local
  // emitter and claim authority are shared without an Electron parent relay.
  broadcast:createBroadcastService(null),
  skillSync:createSkillSyncService(),
  mcpSync:createMcpSyncService({listMcpServerStatuses:params=>agent('listMcpServerStatuses',params),setWorkspaceMcpTrust:params=>agent('setWorkspaceMcpTrust',params)}),
  pluginSync:createPluginSyncService(),
  userConfigSync:createUserConfigSyncService(),
  deviceSyncState:createDeviceSyncStateService({filePath:join(profile,'device-sync-state.json')}),
  settingsSync:createSettingsSyncService({settingService}),
  promptAttachmentTransfer:createLocalPromptAttachmentTransferService(),
  mediaPreview:createMediaPreviewService({fileService}),
  sourceServerWorkspace:createSourceServerWorkspaceService(),
 };
 local.setting.update=(...args)=>callElectronPrivateSetting({settingService},local.settingsSchema,'setting.update',args);
 const credentialTransactionService=Object.fromEntries(['loadMany','updateMany'].map(method=>[method,async(...args)=>{await ready();return credential[method](...args);} ]));
 hostPorts.set(local,{settingService,credentialService:credentials,credentialTransactionService,
  credentialPrivateService:credential,credentialCipherProvider,ensureCredentialReady:ready,credentialFilePath:credentialFile,broadcastService:local.broadcast});
 return local;
}
