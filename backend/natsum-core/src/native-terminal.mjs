// 只给 Gloom 终端的 createRequire 提供依赖适配。其他服务继续直接加载原版 node-pty。
import {createRequire,registerHooks} from 'node:module';
import {release} from 'node:os';
const owner=new URL('../../../frontend/gloom-app/package.json',import.meta.url);
const require=createRequire(owner);
let registered=false;

export function spawnNativeTerminal(pty,file,args,options,platform=process.platform){
 let session;
 try{session=pty.spawn(file,args,options);}
 catch(error){
  // 某些 Windows 10 环境可以加载 conpty.dll，但它无法创建控制台。
  // 这是启动子进程前的确定错误。其他启动错误交还原服务，不能重复启动 shell。
  if(platform!=='win32'||options?.useConptyDll!==true||!/^Cannot launch conpty$/i.test(error?.message??''))throw error;
  session=pty.spawn(file,args,{...options,useConptyDll:false});
 }
 if(platform==='win32'){
  // node-pty 1.1.0 can leave the conout listener alive after a normal
  // shell exit. onExit runs after the output pipe has finished draining.
  // Close only this PTY's input and relay. Calling kill() on an exited
  // terminal can target a stale handle and interferes with native cleanup.
  const agent=session?._agent;
  const relay=agent?._conoutSocketWorker;
  if(typeof relay?.dispose==='function'&&typeof session.onExit==='function'){
   session.onExit(()=>{
    if(agent.inSocket&&!agent.inSocket.destroyed)agent.inSocket.destroy();
    if(!relay._isDisposed)relay.dispose();
   });
  }
 }
 return session;
}
export function spawn(file,args,options){
 return spawnNativeTerminal(require('node-pty/lib/index.js'),file,args,options);
}
export function bindNatsumTerminal(terminal){
 if(process.platform!=='win32')return terminal;
 if(!registered){
  registerHooks({resolve(specifier,context,next){
   if(specifier==='node-pty'&&context.parentURL===owner.href)return {url:import.meta.url,shortCircuit:true};
   return next(specifier,context);
  }});
  registered=true;
 }
 // node-pty 1.1.0 在 18309 之前使用 winpty。向 xterm 传递实际后端，避免按较新的 ConPTY 处理换行。
 if(Number(release().split('.')[2])>=18309)return terminal;
 return {...terminal,async create(options){
  const result=await terminal.create(options);
  return {...result,windowsPty:{...result.windowsPty,backend:'winpty'}};
 }};
}
