// Reuse the existing Natsum launcher/owner; never start a second model engine.
import {spawn} from 'node:child_process';
import {createServer} from 'node:net';
import {lstat,open,access,mkdir,readFile} from 'node:fs/promises';
import {constants} from 'node:fs';
import {homedir} from 'node:os';
import {dirname,join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const alive=pid=>{if(!Number.isSafeInteger(pid)||pid<1)return false;try{process.kill(pid,0);return true;}catch(error){return error.code==='EPERM';}};
const exists=path=>access(path).then(()=>true,()=>false);
function origin(value){const url=new URL(value);if(url.protocol!=='http:'||!['127.0.0.1','localhost'].includes(url.hostname)||!url.port||url.username||url.password||url.search||url.hash||!['','/'].includes(url.pathname))throw Error('Natsum Source upstream must be an exact loopback HTTP origin');return url.origin;}
async function receipt(path){
 let file;try{
  if(process.platform==='win32'&&(await lstat(path)).isSymbolicLink())throw Error('Owner receipt is a link');
  file=await open(path,constants.O_RDONLY|(constants.O_NOFOLLOW??0));const info=await file.stat();
  if(!info.isFile()||info.size>65536||(process.platform!=='win32'&&(info.mode&0o077))||typeof process.getuid==='function'&&info.uid!==process.getuid())throw Error('Natsum owner receipt must be private to the current OS user');
  const row=JSON.parse(await file.readFile('utf8'));
  if(row.version!==1||!Number.isSafeInteger(row.ownerPid)||typeof row.capability!=='string'||row.capability.length<32||typeof row.workspace!=='string')throw Error('Invalid Natsum owner receipt');
  row.origin=origin(row.origin);return row;
 }catch(error){if(error.code==='ENOENT')return null;throw error;}finally{await file?.close();}
}
function handle(row,owned=false,child){
 const headers={'Content-Type':'application/json','Origin':row.origin,'X-Natsum-Intent':'1','X-Natsum-Local-Capability':row.capability};
 const request=async(path,body,signal)=>{
  const response=await fetch(row.origin+'/natsum-files/v1/natsum/'+path,{method:'POST',headers,body:JSON.stringify(body),...(signal?{signal}:{})});
  const data=await response.json();if(!response.ok)throw Object.assign(Error(data.error?.message??'Natsum owner request failed'),{code:data.error?.code,status:response.status});return data.value;
 };
 return {origin:row.origin,workspace:row.workspace,ownerPid:row.ownerPid,owned,request,
  async verify(){const status=await request('sourceApiControl',{method:'status'},AbortSignal.timeout(5000));if(status.ownerPid!==row.ownerPid||status.workspace!==row.workspace)throw Error('Natsum owner identity changed');return status;},
  async release(){
   if(!owned||!alive(row.ownerPid))return {stopped:false};
   // Failure is never permission to terminate. These flags come from the same
   // native Runs/actors/model routes and the original worktree owner.
   try{
    const activity=await request('platform',{method:'getDesktopSessionActivity',args:[]},AbortSignal.timeout(5000));
    const status=await request('sourceApiControl',{method:'status'},AbortSignal.timeout(5000));
    if(status.ownerPid!==row.ownerPid||activity.runningAgentSessionCount!==0||(status.worktreeActivities??[]).length||status.sourceApi)return {stopped:false,busy:true};
    if(process.platform==='win32'){
     const ack=await request('sourceApiControl',{method:'releaseDesktop',params:{ownerPid:row.ownerPid}},AbortSignal.timeout(5000));
     if(ack.closing!==true)return {stopped:false,busy:true};
    }else process.kill(row.ownerPid,'SIGTERM');
    // desktop.py returns after creating its detached backend, so an Electron
    // launcher has no ChildProcess for that PID. Observe this exact process
    // leaving before the next launch can try the same configured port. The
    // original idle guard and single SIGTERM above remain the only authority.
    if(child)await Promise.race([new Promise(resolve=>child.once('exit',resolve)),new Promise(resolve=>{const timer=setTimeout(resolve,5000);timer.unref?.();})]);
    else {const end=Date.now()+5000;while(alive(row.ownerPid)&&Date.now()<end)await new Promise(resolve=>setTimeout(resolve,40));}
    return {stopped:!alive(row.ownerPid)};
   }catch{return {stopped:false,busy:true};}
  }};
}
// Private desktop composition seam; callers must match the immutable launch
// metadata before obtaining the same owner/idle-release handle used by Source.
export async function connectNatsumSourceOwnerReceipt(path,{ownerPid,workspace,upstream,owned=false}={}){
 const row=await receipt(path);
 if(!row||row.ownerPid!==ownerPid||row.workspace!==workspace||row.origin!==origin(upstream)||typeof owned!=='boolean')throw Error('Natsum desktop owner receipt does not match its launch');
 const current=handle(row,owned);await current.verify();return current;
}
async function unusedPort(){return new Promise((resolve,reject)=>{const server=createServer();server.once('error',reject);server.listen(0,'127.0.0.1',()=>{const port=server.address().port;server.close(error=>error?reject(error):resolve(port));});});}

export async function acquireNatsumSourceOwner({serverRoot,env=process.env}={}){
 const state=resolve(env.NATSUM_SOURCE_STATE_DIR??join(serverRoot,'natsum-data'));
 const desktop=process.platform==='darwin'?join(homedir(),'Library/Application Support/Natsum'):join(env.XDG_DATA_HOME??join(homedir(),'.local/share'),'Natsum');
 const files=env.NATSUM_SOURCE_OWNER_FILE?[resolve(env.NATSUM_SOURCE_OWNER_FILE)]:[join(state,'features/source-owner.json'),join(desktop,'features/source-owner.json')];
 const explicit=env.NATSUM_SOURCE_UPSTREAM?origin(env.NATSUM_SOURCE_UPSTREAM):undefined;
 if(explicit&&env.NATSUM_LOCAL_CAPABILITY){
  const info=await fetch(explicit+'/natsum-files/v1/workspace/info',{method:'POST',headers:{'Content-Type':'application/json',Origin:explicit},body:'{}',signal:AbortSignal.timeout(5000)}).then(response=>response.json());
  const controller=handle({origin:explicit,workspace:info.value.root,ownerPid:Number(env.NATSUM_OWNER_PID),capability:env.NATSUM_LOCAL_CAPABILITY});
  // A direct explicit upstream may omit PID; status is still verified through
  // its private capability before any server is exposed.
  if(!controller.ownerPid){const status=await controller.request('sourceApiControl',{method:'status'});return handle({origin:explicit,workspace:status.workspace,ownerPid:status.ownerPid,capability:env.NATSUM_LOCAL_CAPABILITY});}
  await controller.verify();return controller;
 }
 for(const path of files){
  const row=await receipt(path);if(!row||explicit&&row.origin!==explicit)continue;
  if(!alive(row.ownerPid))continue;
  const current=handle(row);await current.verify();return current;
 }
 if(explicit)throw Object.assign(Error('Explicit Natsum upstream requires its private owner receipt/capability'),{code:'natsum_source_owner_required'});
 if(!env.NATSUM_SOURCE_OWNER_FILE){
  let old;try{old=JSON.parse(await readFile(join(desktop,'process.json'),'utf8'));}catch(error){if(error.code!=='ENOENT')throw error;}
  if(old&&alive(old.pid))throw Object.assign(Error('An existing Natsum app is running without the current source-owner bridge; reopen the updated app normally'),{code:'natsum_source_owner_update_required'});
 }
 const candidates=[env.NATSUM_SOURCE_ROOT,fileURLToPath(new URL('../../../',import.meta.url)),fileURLToPath(new URL('./natsum/',import.meta.url))].filter(Boolean);
 let root;for(const path of candidates)if(await exists(join(path,'scripts/run_local.py'))){root=resolve(path);break;}
 if(!root)throw Object.assign(Error('Natsum source/runtime launcher is missing from this Source Server release'),{code:'natsum_source_runtime_missing'});
 if(!await exists(join(root,'frontend/gloom-app/natsum-web-dist/natsum.html')))throw Object.assign(Error('Build the existing Natsum frontend before starting the source owner'),{code:'natsum_source_assets_missing'});
 const workspace=resolve(env.NATSUM_SOURCE_WORKSPACE??join(homedir(),'Natsum Workspace'));
 await mkdir(workspace,{recursive:true});await mkdir(state,{recursive:true,mode:0o700});
 const python=env.NATSUM_SOURCE_PYTHON??(await exists(join(root,'runtime/python/bin/python3'))?join(root,'runtime/python/bin/python3'):'python3');
 const port=await unusedPort();
 const child=spawn(python,['-u',join(root,'scripts/run_local.py'),'--workspace',workspace,'--port',String(port),'--state-dir',state],{
  cwd:root,env:{...env,NATSUM_DATA_ROOT:state,PYTHONDONTWRITEBYTECODE:'1',PATH:dirname(process.execPath)+':'+(env.PATH??'/usr/bin:/bin')},stdio:['ignore','pipe','inherit']});
 const selectedOrigin='http://127.0.0.1:'+port;
 try{
  let startup='';
  await new Promise((resolve,reject)=>{
   let timer;
   const settle=(error)=>{clearTimeout(timer);child.off('error',onError);child.off('exit',onExit);child.stdout.off('data',onData);error?reject(error):resolve();};
   const onError=error=>settle(error),onExit=code=>settle(Error('Natsum managed owner exited before readiness ('+code+')'));
   const onData=chunk=>{startup+=chunk.toString();if(startup.length>65536)return settle(Error('Invalid managed owner startup response'));if(startup.includes('\n')){try{const info=JSON.parse(startup.split('\n')[0]);if(info.port!==port)throw Error('Natsum managed owner port mismatch');settle();}catch(error){settle(error);}}};
   timer=setTimeout(()=>settle(Error('Natsum managed owner startup timed out')),20000);
   child.once('error',onError);child.once('exit',onExit);child.stdout.on('data',onData);
  });
  child.stdout.resume();
  // This ordinary metadata request initializes the existing owned worker, which
  // publishes its private receipt. It does not discover/load/generate a model.
  const response=await fetch(selectedOrigin+'/natsum-files/v1/natsum/gloom',{method:'POST',headers:{Origin:selectedOrigin,'Content-Type':'application/json','X-Natsum-Intent':'1'},body:JSON.stringify({service:'runtime',method:'describe',args:[]}),signal:AbortSignal.timeout(20000)});
  if(!response.ok)throw Error('Natsum managed owner service registry did not become ready');
  const row=await receipt(join(state,'features/source-owner.json'));
  if(!row||row.ownerPid!==child.pid||row.origin!==selectedOrigin)throw Error('Natsum managed owner receipt did not match its process');
  const current=handle(row,true,child);await current.verify();return current;
 }catch(error){
  child.stdout.resume();
  // Startup failure does not authorize killing a process that may already be
  // serving a local user. Only a verified receipt and the same idle guard can
  // release the child we launched; an unreachable owner stays fail-closed.
  try{const row=await receipt(join(state,'features/source-owner.json'));if(row?.ownerPid===child.pid&&row.origin===selectedOrigin)await handle(row,true,child).release();}catch{}
  throw error;
 }
}
