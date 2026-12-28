// Local capability transport into the already-running canonical Natsum owner.
// Only an OS-private receipt can select that owner. No model/account credential
// is copied into an Electron registry or sent to a remote source machine.
import {constants} from 'node:fs';
import {lstat,open,realpath} from 'node:fs/promises';
import {dirname,isAbsolute} from 'node:path';

function validate(row){
 const url=new URL(row.origin);
 if(url.protocol!=='http:'||!['127.0.0.1','localhost'].includes(url.hostname)||!url.port||url.username||url.password||url.search||url.hash||url.pathname!=='/')throw Error('Exact local Natsum owner origin required');
 if(!isAbsolute(row.workspace??'')||!isAbsolute(row.profile??'')||typeof row.capability!=='string'||row.capability.length<32||!Number.isSafeInteger(row.ownerPid)||row.ownerPid<1)throw Error('Invalid private Natsum owner context');
 return Object.freeze({origin:url.origin,workspace:row.workspace,profile:row.profile,capability:row.capability,ownerPid:row.ownerPid});
}
function validCookie(value){if(typeof value!=='string'||value.length>512||value!==''&&!/^natsum_deeksuck_session=[A-Za-z0-9_-]+$/.test(value))throw Error('Invalid private Electron account cookie');return value;}

export function createNatsumElectronOwnerTransport(input,{fetchImpl=fetch}={}){
 const context=validate(input);
 let accountCookie=input.accountCookie===undefined?undefined:validCookie(input.accountCookie);
 const headers={'Content-Type':'application/json',Origin:context.origin,'X-Natsum-Intent':'1','X-Natsum-Local-Capability':context.capability};
 const send=(name,body,signal)=>fetchImpl(context.origin+'/natsum-files/v1/natsum/'+name,{method:'POST',headers:{...headers,...(accountCookie===undefined?{}:{Cookie:accountCookie})},body:JSON.stringify(body),...(signal?{signal}:{})});
 const value=async response=>{
  const body=await response.json();
  if(!response.ok||!Object.hasOwn(body,'value'))throw Object.assign(Error(body.error?.message??'Natsum owner request failed'),{status:response.status,code:body.error?.code});
  return body.value;
 };
 return {context,
  async verify(){
   const status=await value(await send('sourceApiControl',{method:'status'},AbortSignal.timeout(5000)));
   if(status.ownerPid!==context.ownerPid||status.workspace!==context.workspace)throw Error('Natsum owner identity changed');
   return status;
  },
  request(action,request,signal){
   if(action!=='gloom')throw Error('Electron registry must use the original service channel');
   // Original local contracts carry their physical workspace on the target.
   // The capability endpoint still verifies that this is a registered local
   // project before selecting its canonical per-workspace service owner.
   const target=request?.args?.[0];
   const workspacePath=target?.workspacePath??target?.workspace?.workspacePath??context.workspace;
   if(typeof workspacePath!=='string'||!isAbsolute(workspacePath)||workspacePath.includes('\0'))throw Error('Physical local workspace required');
   return send('sourceService',{workspacePath,request},signal);
  },
  async requestPrivate(method,args=[],signal){return value(await send('electronHost',{method,args,workspacePath:context.workspace},signal));},
  bindAccountCookie(value){accountCookie=validCookie(value);},
  // Pass only to the trusted original Window Host child, never to ExtensionHost,
  // a renderer, describe/catalog metadata or a Source Server remote process.
  childEnvironment(){return {NATSUM_ELECTRON_OWNER_CONTEXT:JSON.stringify({...context,...(accountCookie===undefined?{}:{accountCookie})})};},
 };
}

export async function connectNatsumElectronOwner(receiptFile){
 if(typeof receiptFile!=='string'||!isAbsolute(receiptFile))throw Error('Explicit private Natsum receipt path required');
 let file;
 try{
  if(process.platform==='win32'&&(await lstat(receiptFile)).isSymbolicLink())throw Error('Owner receipt is a link');
  file=await open(receiptFile,constants.O_RDONLY|(constants.O_NOFOLLOW??0));
  const stat=await file.stat();
  if(!stat.isFile()||stat.size>65536||(process.platform!=='win32'&&(stat.mode&0o077))||typeof process.getuid==='function'&&stat.uid!==process.getuid())throw Error('Natsum owner receipt must belong exclusively to this OS user');
  const row=JSON.parse(await file.readFile('utf8'));
  if(row.version!==1)throw Error('Unsupported Natsum owner receipt');
  const owner=createNatsumElectronOwnerTransport({...row,profile:await realpath(dirname(receiptFile))});
  process.kill(owner.context.ownerPid,0);
  await owner.verify();return owner;
 }finally{await file?.close();}
}

export function natsumElectronOwnerFromEnvironment(env=process.env){
 const raw=env.NATSUM_ELECTRON_OWNER_CONTEXT;
 if(!raw||raw.length>65536)throw Error('Verified Main-to-Host owner context is required');
 return createNatsumElectronOwnerTransport(JSON.parse(raw));
}
