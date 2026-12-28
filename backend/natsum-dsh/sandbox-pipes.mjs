// Node's named stdio streams require permissions not granted to a restricted
// Windows token. Reuse DSH's anonymous pipes inside the confined CLI only.
// No IPC service or second token, and the process still owns its children.
import {ChildProcess} from 'node:child_process';
import {createWriteStream,closeSync} from 'node:fs';
import {Readable} from 'node:stream';
import {dshRequire} from './dsh-dependencies.mjs';

const ffi=dshRequire('koffi');
const {loadWin32ProcessBindings,throwLastError}=dshRequire('@deepseek-ai/dsh-win32-process');
const api=loadWin32ProcessBindings();
const openFd=ffi.load(null).func('uv_open_osfhandle','int',['void *']);

function descriptor(handle){
 const fd=openFd(handle);
 if(fd<0)throw Error('Could not open Windows pipe descriptor');
 return fd;
}

// Same PeekNamedPipe + ReadFile contract as DSH drainPipe, delivered as a
// backpressured Node stream. Keep libuv workers free while children are idle.
function output(handle){
 let timer,closed=false;
 const available=Buffer.alloc(4);
 const reader=new Readable({
  read(){if(!timer)pull();},
  destroy(error,done){
   clearTimeout(timer);
   if(!closed)api.closeHandle(handle);
   closed=true;
   done(error);
  }
 });
 function pull(){
  timer=undefined;
  if(closed||reader.destroyed)return;
  try{
   if(!api.peekNamedPipe(handle,null,0,null,available,null)){
    const code=api.getLastError();
    if(code===109||code===232){reader.push(null);return;}
    throw Error('Cannot read Windows command output ('+code+')');
   }
   const count=available.readUInt32LE();
   if(count){
    const chunk=Buffer.alloc(Math.min(65536,count));
    if(!api.readFile(handle,chunk,chunk.length,available,null))throwLastError(api,'ReadFile');
    if(!reader.push(chunk.subarray(0,available.readUInt32LE())))return;
   }
   timer=setTimeout(pull,count?1:12);
  }catch(error){reader.destroy(error);}
 }
 return reader;
}

function channel(index){
 const a=Buffer.alloc(8),b=Buffer.alloc(8);
 if(!api.createPipe(a,b,null,0))throwLastError(api,'CreatePipe');
 const read=ffi.decode(a,'void *'),write=ffi.decode(b,'void *');
 const local=index===0?write:read,remote=index===0?read:write;
 let fd;
 try{
  fd=descriptor(remote);
  const stream=index===0?createWriteStream(null,{fd:descriptor(local)}):output(local);
  return {index,fd,stream};
 }catch(error){
  if(fd===undefined)api.closeHandle(remote);
  else closeSync(fd);
  api.closeHandle(local);
  throw error;
 }
}

// Only the transport that obtained a Windows ACL lease chooses the shell
// adapter. The permission check and restricted token remain with the CLI.
const owner=process.env.NATSUM_SANDBOX_SHELL_OWNER;
delete process.env.NATSUM_SANDBOX_SHELL_OWNER;
const adapt=owner==='pi'?(await import('../natsum-pi/windows-shell.mjs')).piWindowsShell:
 owner==='zcode'?(await import('../natsum-zcode/windows-shell.mjs')).zcodeWindowsShell:null;
const original=ChildProcess.prototype.spawn;
ChildProcess.prototype.spawn=function(options){
 if(adapt)options=adapt(options);
 const mode=options?.stdio??'pipe';
 if(!Array.isArray(mode)&&!['pipe','overlapped'].includes(mode))return original.call(this,options);
 const stdio=Array.isArray(mode)?[...mode]:[mode,mode,mode],pipes=[];
 let ready=false;
 try{
  for(let i=0;i<3;i++){
   if(!['pipe','overlapped'].includes(stdio[i]??'pipe'))continue;
   const pipe=channel(i);
   pipes.push(pipe);
   stdio[i]=pipe.fd;
  }
  if(!pipes.length)return original.call(this,options);
  const code=original.call(this,{...options,stdio});
  if(code)return code;
  const readers=[];
  for(const {index,stream} of pipes){
   this.stdio[index]=this[['stdin','stdout','stderr'][index]]=stream;
   if(index!==0)readers.push(stream);
   else this.once('exit',()=>stream.destroy());
  }
  // An inherited descriptor isn't counted in ChildProcess's native pipe
  // lifecycle. Delay close until the last readable byte has been delivered.
  const emit=this.emit;
  this.emit=function(event,...args){
   if(event!=='close')return emit.call(this,event,...args);
   const pending=readers.filter(stream=>!stream.closed);
   if(!pending.length)return emit.call(this,event,...args);
   let remaining=pending.length;
   for(const stream of pending)stream.once('close',()=>{if(!--remaining)emit.call(this,event,...args);});
   return true;
  };
  ready=true;
  return code;
 }finally{
  for(const {fd,stream} of pipes){
   closeSync(fd);
   if(!ready)stream.destroy();
  }
 }
};
