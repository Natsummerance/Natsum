// Chromium owns the isolated request. Validate the file again at handoff.
import {createHash} from 'node:crypto';
import {constants} from 'node:fs';
import {lstat,mkdir,mkdtemp,open,realpath,rename,rm} from 'node:fs/promises';
import {join} from 'node:path';

async function cache(root,create){
 let path=await realpath(root);
 for(const name of ['updates','installers']){
  path=join(path,name);
  if(create)await mkdir(path,{recursive:true,mode:0o700});
  const info=await lstat(path);
  if(!info.isDirectory()||await realpath(path)!==path||
     (typeof process.getuid==='function'&&info.uid!==process.getuid()))throw Error('Invalid update directory');
 }
 return path;
}

async function verifiedFile(file,release,signal){
 const info=await lstat(file);
 if(!info.isFile()||info.size!==release.bytes||info.nlink!==1||
    (typeof process.getuid==='function'&&info.uid!==process.getuid()))return false;
 const handle=await open(file,constants.O_RDONLY|(constants.O_NOFOLLOW??0));
 try{
  const descriptor=await handle.stat();
  if(descriptor.dev!==info.dev||descriptor.ino!==info.ino)return false;
  const hash=createHash('sha256');
  for await (const chunk of handle.createReadStream({autoClose:false,signal}))hash.update(chunk);
  const final=await lstat(file);
  return final.isFile()&&final.size===info.size&&final.dev===info.dev&&final.ino===info.ino&&
   final.mtimeMs===info.mtimeMs&&hash.digest('hex')===release.sha256;
 }finally{await handle.close();}
}

export async function verifiedInstaller(root,release,signal){
 try{
  const file=join(await cache(root,false),release.name);
  return await verifiedFile(file,release,signal)?file:null;
 }catch(error){
  if(error.code==='ENOENT')return null;
  throw error;
 }
}

function allowed(url,source){
 if(url===source)return true;
 // 只有 GitHub 的公开附件才会跳转至其对象存储。镜像不接受任意跳转。
 if(!source.startsWith('https://github.com/'))return false;
 try{
  const target=new URL(url);
  return target.protocol==='https:'&&!target.username&&!target.password&&!target.port&&
   ['release-assets.githubusercontent.com','objects.githubusercontent.com'].includes(target.hostname);
 }catch{return false;}
}

async function receive(session,source,file,release,signal,progress){
 signal.throwIfAborted();
 return new Promise((resolve,reject)=>{
  let active,settled=false;
  // DNS 或连接失败时 Chromium 可能不产生 will-download。不要让一次握手占满整包下载的时限。
  const handshake=setTimeout(()=>finish(Error('Update server did not respond')),30000);
  const finish=error=>{
   if(settled)return;
   settled=true;
   clearTimeout(handshake);
   signal.removeEventListener('abort',abort);
   if(error)reject(error);
   else resolve();
  };
  const abort=()=>{
   finish(signal.reason);
   active?.cancel();
  };
  signal.addEventListener('abort',abort,{once:true});
  session.webRequest.onBeforeRequest((details,callback)=>callback({cancel:settled||!allowed(details.url,source)}));
  // 即使在握手中途取消，会话稍后发来的 will-download 也必须被拦下，防止弹出系统另存为窗口。
  session.on('will-download',(event,item)=>{
   if(settled||active){event.preventDefault();return;}
   clearTimeout(handshake);
   try{
    const chain=item.getURLChain(),size=item.getTotalBytes();
    if(chain[0]!==source||!chain.every(url=>allowed(url,source))||(size>0&&size!==release.bytes))
     throw Error('Unexpected update response');
    active=item;
    item.setSavePath(file);
    item.on('updated',(_event,state)=>{
     if(settled)return;
     const bytes=item.getReceivedBytes();
     if(state==='interrupted'||bytes>release.bytes){
      finish(Error('Update download interrupted'));
      item.cancel();
     }else progress(bytes);
    });
    item.once('done',(_event,state)=>finish(state==='completed'?undefined:Error('Incomplete update download')));
   }catch(error){event.preventDefault();finish(error);}
  });
  try{session.downloadURL(source);}
  catch(error){finish(error);}
 });
}

export async function downloadRelease({root,release,createSession,signal,progress}){
 const directory=await cache(root,true);
 signal.throwIfAborted();
 const existing=await verifiedInstaller(root,release,signal);
 if(existing)return existing;
 const path=join(directory,release.name);
 let failure;
 for(const url of release.urls){
  signal.throwIfAborted();
  const work=await mkdtemp(join(directory,'.download-'));
  try{
   const file=join(work,release.name);
   const timeout=AbortSignal.any([signal,AbortSignal.timeout(30*60*1000)]);
   await receive(createSession(),url,file,release,timeout,progress);
   if(!await verifiedFile(file,release,signal))throw Error('Natsum installer checksum mismatch');
   signal.throwIfAborted();
   await rename(file,path);
   return path;
  }catch(error){
   signal.throwIfAborted();
   failure=error;
   progress(0);
  }finally{await rm(work,{recursive:true,force:true});}
 }
 throw failure;
}
