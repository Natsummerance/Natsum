// Keep native CLI stdio and process trees. The lease owner has no model data
// and is deliberately outside the Job which cancels the interactive worker.
import {closeSync,existsSync,mkdirSync,mkdtempSync,realpathSync,rmSync,statSync} from 'node:fs';
import {join,parse,resolve} from 'node:path';
import {createInterface} from 'node:readline';
import {dshRequire} from './dsh-dependencies.mjs';
import {windowsShell,commandFromEnvironment,shellEnvironment} from './windows-command.mjs';

if(process.platform!=='win32')throw Error('Windows only');
const {AclSandbox,AclWriteGrant,workspaceWriteSid}=dshRequire('@deepseek-ai/dsh-sandbox-windows-acl');
const {SUBPROCESS_CONTROL_ENV,SUBPROCESS_CONTROL_FD}=dshRequire('@deepseek-ai/dsh-subprocess/control');

function directory(path){
 const actual=realpathSync.native(path);
 if(!/^[A-Z]:\\/i.test(actual)||actual===parse(actual).root||actual.toLowerCase()!==resolve(path).toLowerCase()||
    !statSync(actual).isDirectory())throw Error('A local, canonical non-root directory is required');
 return actual;
}

async function confined(options,command,args,stdio,env){
 const sandbox=new AclSandbox({...options,mode:'workspace-write',manageDacls:false,tempDir:null});
 await sandbox.init();
 try{
  if(env){
   // This one-shot launcher exits with its child. Apply project values
   // only after the trusted runner and restricted token are initialized.
   for(const key of Object.keys(process.env))if(!(key in env))delete process.env[key];
   Object.assign(process.env,env);
  }
  const passControl=!env&&stdio==='inherit'&&process.env[SUBPROCESS_CONTROL_ENV]==='pipe';
  const child=sandbox.spawn({command,args,stdio,...(passControl?{controlFileDescriptor:SUBPROCESS_CONTROL_FD}:{})});
  if(passControl)closeSync(SUBPROCESS_CONTROL_FD);
  return (await child.wait()).exitCode;
 }finally{sandbox.dispose();}
}

// A restricted-token API can be present without effective enforcement, e.g.
// in compatibility layers. Exercise both directions in private scratch space
// before granting anything on a project or persistent profile.
async function probe(temp){
 const root=mkdtempSync(join(temp,'acl-check-'));
 const inside=join(root,'allow'),outside=join(root,'deny');
 const writeSid=workspaceWriteSid(root);
 try{
  mkdirSync(inside);
  const grant=AclWriteGrant.create(writeSid);
  try{
   grant.add(inside);
   const nested="const fs=require('node:fs');fs.writeFileSync(process.argv[1],'ok');try{fs.writeFileSync(process.argv[2],'no');process.exitCode=1;}catch(e){if(!['EACCES','EPERM'].includes(e.code))throw e;}";
   const code=await confined({writableDirs:[inside],writeSid},process.execPath,
    ['-e',"const r=require('node:child_process').spawnSync(process.execPath,['-e',...process.argv.slice(1)],{stdio:'inherit'});process.exitCode=r.status??1;",
     nested,join(inside,'proof'),outside],'pipe');
   return code===0&&existsSync(join(inside,'proof'))&&!existsSync(outside);
  }finally{grant.dispose();}
 }finally{rmSync(root,{recursive:true,force:true});}
}

// Upstream keeps a shared, inheritable FILE_DELETE_CHILD deny for its
// standing workspace grants. Our grants are revocable. On the final release
// discard ONLY that exact extra ACE if every other ACE is still present.
// An externally edited ACL must never be replaced with an old snapshot.
function accessControl(){
 const ffi=dshRequire('koffi'),api=ffi.load('advapi32.dll'),kernel=ffi.load('kernel32.dll');
 const get=api.func('GetNamedSecurityInfoW','uint32',['str16','int','uint32',...Array(5).fill('void *')]);
 const set=api.func('SetNamedSecurityInfoW','uint32',['str16','int','uint32',...Array(4).fill('void *')]);
 const lengthOf=api.func('GetSecurityDescriptorLength','uint32',['void *']);
 const restore=api.func('SetFileSecurityW','int',['str16','uint32','void *']);
 const remove=api.func('DeleteAce','int',['void *','uint32']);
 const free=kernel.func('LocalFree','void *',['void *']);
 const drive=kernel.func('GetDriveTypeW','uint32',['str16']);
 const volume=kernel.func('GetVolumeInformationW','int',['str16','void *','uint32','void *','void *','void *','void *','uint32']);
 const entries=ptr=>{
  if(!ptr)return [];
  const bytes=Buffer.from(ffi.view(ptr,8)),length=bytes.readUInt16LE(2),count=bytes.readUInt16LE(4);
  if(length<8||count>(length-8)/4)throw Error('Invalid ACL');
  const acl=Buffer.from(ffi.view(ptr,length)),aces=[];
  let offset=8;
  for(let i=0;i<count;i++){
   const size=acl.readUInt16LE(offset+2);
   if(size<4||offset+size>length)throw Error('Invalid ACE');
   aces.push(acl.toString('hex',offset,offset+size));
   offset+=size;
  }
  return aces;
 };
 function inspect(path,action){
  const descriptor=Buffer.alloc(8),dacl=Buffer.alloc(8),label=Buffer.alloc(8);
  if(get(path,1,4|0x10,null,null,dacl,label,descriptor))throw Error('Cannot inspect sandbox directory');
  try{
   const ptr=ffi.decode(dacl,'void *');
   if(!ptr)throw Error('No file ACL');
   const sd=ffi.decode(descriptor,'void *');
   return action(ptr,entries(ptr),entries(ffi.decode(label,'void *')),sd);
  }finally{free(ffi.decode(descriptor,'void *'));}
 }
 const ambient='0102140040000000010100000000000100000000';
 // DSH may already own a standing workspace grant. Its exact inheritable
 // Low / no-write-up ACE and S-1-4-x-y capability can safely coexist with
 // our short-lived grant. Never lower an unrelated existing integrity rule.
 const low='1103140001000000010100000000001000100000';
 const dshCapability=/^00031800560111000102000000000004[0-9a-f]{16}$/;
 const unchanged=(current,original)=>{
  const rest=[...current];
  for(const ace of original){
   const index=rest.indexOf(ace);
   if(index===-1)return false;
   rest.splice(index,1);
  }
  // SetNamedSecurityInfo can materialize an inherited copy of an
  // existing explicit ACE. Accept only those otherwise identical copies.
  return rest.every(hex=>{
   const copy=Buffer.from(hex,'hex');
   if(!(copy[1]&0x10))return false;
   copy[1]&=~0x10;
   return original.includes(copy.toString('hex'));
  });
 };
 return {
  capture(path){
   const root=parse(path).root,flags=Buffer.alloc(4);
   if(drive(root)!==3||!volume(root,null,0,null,null,flags,null,0)||!(flags.readUInt32LE(0)&8))
    throw Error('A local volume with persistent ACLs is required');
   return inspect(path,(_,aces,labels,sd)=>{
    // Do not alter an existing integrity policy or merge an unrelated
    // explicit Everyone deny into the sandbox's shared entry.
    const shared=labels.length===1&&labels[0]===low&&aces.includes(ambient)&&aces.some(a=>dshCapability.test(a));
    if((labels.length&&!shared)||aces.some(a=>a.startsWith('01')&&a!==ambient&&a.slice(16)===ambient.slice(16)))
     throw Error('Existing access policy');
    const descriptor=Buffer.from(new Uint8Array(ffi.view(sd,lengthOf(sd))));
    // The descriptor must remain self-relative and contain a real DACL.
    if((descriptor.readUInt16LE(2)&0x8004)!==0x8004||descriptor.readUInt32LE(16)===0)throw Error('Invalid file descriptor');
    const {dev,ino}=statSync(path,{bigint:true});
    return {aces,descriptor,dev,ino};
   });
  },
  cleanup(path,before){
   if(before.aces.includes(ambient))return;
   const {dev,ino}=statSync(path,{bigint:true});
   if(dev!==before.dev||ino!==before.ino)throw Error('Sandbox directory changed');
   const removed=inspect(path,(ptr,aces,labels)=>{
    const index=aces.indexOf(ambient);
    if(index<0||labels.length)return;
    aces.splice(index,1);
    if(!unchanged(aces,before.aces))return;
    if(!remove(ptr,index)||set(path,1,4,null,null,ptr,null))throw Error('Cannot remove temporary sandbox deny');
    return true;
   });
   // First propagate removal of the inherited deny. Then put back the
   // directory's own inheritance flags without re-propagating a stale ACL.
   if(removed)inspect(path,(_,aces,labels)=>{
    if(labels.length||!unchanged(aces,before.aces))return;
    // DSH already removed its label. The saved projection may have no SACL
    // at all, so restore the DACL only and check the resulting label below.
    if(!restore(path,4,before.descriptor))throw Error('Cannot restore original directory security');
   });
   if(removed)inspect(path,(_,aces,labels)=>{
    if(labels.length||aces.join(':')!==before.aces.join(':'))throw Error('Sandbox ACL was not restored');
   });
  }
 };
}

async function own(){
 const active=new Map(),paths=new Map();
 const acl=accessControl();
 let verified;
 function release(id){
  const lease=active.get(id);
  if(!lease)return;
  active.delete(id);
  let failure;
  try{lease.grant.dispose();}catch(error){failure=error.errors?.[0]??error;}
  for(const key of lease.keys){
   const state=paths.get(key);
   if(--state.users)continue;
   paths.delete(key);
   try{acl.cleanup(state.root,state.before);}catch(error){failure??=error;}
  }
  if(failure)throw Error('Sandbox lease cleanup failed: '+failure.message);
 }
 async function acquire({id,roots}){
  const temp=directory(id);
  if(active.has(id)||!roots.some(path=>directory(path)===temp))throw Error('Invalid sandbox lease');
  verified??=await probe(temp);
  if(!verified)throw Error('No effective token boundary');
  const lease={grant:AclWriteGrant.create(workspaceWriteSid(temp)),keys:[]};
  active.set(id,lease);
  try{
   for(const root of roots.map(directory)){
    const key=root.toLowerCase();
    if(lease.keys.includes(key))continue;
    const state=paths.get(key)??{root,before:acl.capture(root),users:0};
    paths.set(key,state);
    state.users++;
    lease.keys.push(key);
    lease.grant.add(root);
   }
  }catch(error){release(id);throw error;}
 }
 try{
  for await(const line of createInterface({input:process.stdin,terminal:false})){
   try{
    const request=JSON.parse(line);
    if(request.close)release(request.close);
    else await acquire(request);
    process.stdout.write('ok\n');
   }catch(error){
    if(process.env.NATSUM_ACL_DIAGNOSTIC==='1'){
     const stage=String(error.message).split(/(?:[A-Za-z]:[\\/]|\r|\n)/,1)[0].slice(0,120);
     process.stderr.write('Native Windows workspace probe: '+stage+'\n');
    }
    process.stdout.write('unsupported\n');
   }
  }
 }finally{
  for(const id of active.keys())try{release(id);}catch{process.exitCode=1;}
 }
}

function payload(){
 if(process.argv[2]==='shell'){
  const job=JSON.parse(process.env.NATSUM_SHELL_JOB);
  if(!job.nonce||job.nonce!==process.argv[3])throw Error('Invalid Windows shell receipt');
  const env=shellEnvironment(),parts=Number(process.env.NATSUM_PARTS);
  if(!Number.isInteger(parts)||parts<1||parts>1024)throw Error('Invalid Windows shell input');
  env.NATSUM_PARTS=String(parts);
  for(let i=0;i<parts;i++){
   const key='NATSUM_PART_'+i;
   if(typeof process.env[key]!=='string')throw Error('Missing Windows shell input');
   env[key]=process.env[key];
  }
  const {command,args}=windowsShell();
  return {lease:job.lease,command,args:[...args,commandFromEnvironment(env)],env};
 }
 if(process.argv[2]==='formatter'){
  const {lease,command,environment}=JSON.parse(Buffer.from(process.argv[3],'base64url').toString());
  const env=shellEnvironment(),file=process.argv[4];
  if(!file||!command?.[0])throw Error('Missing formatter input');
  for(const [key,value] of Object.entries(environment??{})){
   if(!key||key.includes('=')||key.includes('\0')||typeof value!=='string'||value.includes('\0'))throw Error('Invalid formatter environment');
   if(!/^NATSUM_/i.test(key))env[key]=value;
  }
  const [program,...args]=command.map(arg=>arg.replace('$FILE',()=>file));
  return {lease,command:program,args,env};
 }
 return {lease:process.argv[3],command:process.argv[4],args:process.argv.slice(5)};
}

if(process.argv[2]==='owner')await own();
else if(['run','shell','formatter'].includes(process.argv[2])){
 try{
  const {lease,command,args,env}=payload();
  const {roots,id}=JSON.parse(lease);
  const options={writableDirs:roots.map(directory),writeSid:workspaceWriteSid(directory(id))};
  process.exitCode=await confined(options,command,args,'inherit',env);
 }catch(error){
  // DSH's native runner signature keeps sandbox setup failures separate
  // from a real tool exit. Never retry an unrestricted child.
  process.stderr.write('windows-acl-run: '+error.message+'\n');
  process.exitCode=127;
 }
}else throw Error('Unknown sandbox operation');
