// 每个 Electron 主进程只有一个更新所有者。沿用 Gloom 的状态广播、原生菜单、窗口与设置服务。
import {randomUUID} from 'node:crypto';
import {lstat,readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {artifactSuffix,checkRelease,compareVersion} from './update-feed.mjs';
import {downloadRelease,verifiedInstaller} from './update-download.mjs';
import {handoff,updateExit} from './install-update.mjs';

const interval=4*60*60*1000, retry=20*60*1000;
const idle={kind:'idle',enabled:true};

export function createNatsumUpdates({
 app,BrowserWindow,ipcMain,session,powerMonitor,shell,channels,publish,isTrusted,locale=()=>app.getLocale?.()??'zh-CN',
 root=process.env.NATSUM_ELECTRON_DATA_ROOT,platform=process.platform,arch=process.arch,current,
 installer=app[updateExit],dispatch=handoff,
 enabled=app.isPackaged&&Boolean(process.env.NATSUM_ELECTRON_OWNER_FILE)&&!process.env.NATSUM_ELECTRON_OWNER_FIXTURE&&
  !process.argv.includes('--check-window'),clock=Date.now,check:lookup=checkRelease,
}){
 let settings,suffix,timer,automaticDue=0,initialized=false,stopped=false;
 let requestedRestart,installOnExit;
 let state=idle,target,checking,requested,transfer,paused,opened,revealing,revision=0;
 function set(next){
  if(stopped)return;
  state=next;
  publish(next);
 }
 function show(kind,extra={}){
  set({kind,version:target.version,channel:'stable',enabled:true,...extra});
 }
 function report(win,payload){
  if(win&&!win.isDestroyed()&&isTrusted(win.webContents.getURL()))win.webContents.send(channels.UpdateCheckResult,payload);
 }
 function failure(win){
  report(win,{kind:'error',message:locale().startsWith('zh')?'请检查网络或稍后重试。':'Please check your connection and try again.'});
 }
 function schedule(delay){
  clearTimeout(timer);
  if(stopped||!enabled)return;
  timer=setTimeout(()=>{void check();},delay);
  timer.unref?.();
 }
 function wake(){
  if(clock()>=automaticDue)void check();
 }
 function stop(){
  stopped=true;
  clearTimeout(timer);
  transfer?.controller.abort();
  app.off('browser-window-focus',wake);
  powerMonitor.off('resume',wake);
 }
 function trusted(action){
  return async(event,...args)=>{
   if(!enabled||stopped||!event.senderFrame||event.senderFrame!==event.sender.mainFrame||
      !isTrusted(event.senderFrame.url))throw Error('Unavailable Natsum update action');
   return action(...args);
  };
 }
 async function initialize(service){
  if(initialized)return;
  initialized=true;
  settings=service;
  if(!enabled||!root||!service){enabled=false;set({kind:'idle',enabled:false});return;}
  try{
   current??=JSON.parse(await readFile(new URL('../natsum-version.json',import.meta.url),'utf8')).version;
   compareVersion(current,current);
   const portable=platform==='linux'&&await lstat(join(process.resourcesPath,'portable-linux'))
    .then(file=>file.isFile(),error=>{if(error.code==='ENOENT')return false;throw error;});
   suffix=artifactSuffix(platform,arch,portable);
  }catch{enabled=false;set({kind:'idle',enabled:false});return;}
  ipcMain.handle(channels.DownloadUpdate,trusted(()=>download(false)));
  ipcMain.handle(channels.CancelUpdateDownload,trusted(cancel));
  ipcMain.handle(channels.SkipUpdateVersion,trusted(skip));
  if(installer)installer.plan=async()=>{
   if(installOnExit){
    const release=installOnExit;
    return ()=>dispatch({root,target:release,restart:false,platform});
   }
   if(!target||state.kind!=='update-downloaded'||systemInstaller())return;
   const restart=requestedRestart===target;
   if(!restart){
    const prefs=await Promise.race([settings.get(),new Promise(resolve=>setTimeout(()=>resolve(null),2000))]);
    if(!prefs?.autoDownloadAndInstallUpdates||prefs.skippedElectronUpdateVersions?.stable===target.version)return;
   }
   const release=target;
   return ()=>dispatch({root,target:release,restart,platform});
  };
  ipcMain.handle(channels.QuitAndInstallUpdate,trusted(install));
  app.on('browser-window-focus',wake);
  powerMonitor.on('resume',wake);
  app.once('will-quit',stop);
  automaticDue=clock()+12000;
  schedule(12000);
  set(idle);
 }
 async function refresh(){
  const initial=revision;
  if(!target)set({kind:'checking',enabled:false});
  const next=await lookup({current,suffix});
  const knownReady=target&&state.kind==='update-downloaded'&&next?.name===target.name&&next.sha256===target.sha256;
  const installed=next&&(knownReady||await verifiedInstaller(root,next));
  const prefs=await settings.get();
  if(stopped||revision!==initial)return;
  if(target&&next&&compareVersion(target.version,next.version)>0)throw Error('Older release catalogue');
  if(!next||(!requested&&(next.version===opened||next.version===prefs.skippedElectronUpdateVersions?.stable))){
   target=null;
   set(idle);
   if(requested)report(requested,{kind:'up-to-date',currentVersion:current});
   return;
  }
  if(installOnExit&&compareVersion(next.version,installOnExit.version)>0)installOnExit=undefined;
  target=next;
  if(installed)show('update-downloaded');
  else show('update-available');
  if(requested)report(requested,{kind:installed?'ready':'available',version:target.version});
  else if(!installed&&prefs.autoDownloadAndInstallUpdates===true&&paused!==target.version)await download(true);
 }
 async function check(win){
  if(stopped||!enabled||!suffix)return;
  if(transfer){
   if(win)report(win,{kind:'already-downloading',version:target.version,progress:state.progress});
   return;
  }
  if(revealing)return;
  if(win)requested=win;
  if(checking)return checking;
  checking=refresh().then(()=>{automaticDue=clock()+interval;},()=>{
   automaticDue=clock()+retry;
   // 公网失败时保留已知版本，不能让“检查失败”抹掉已下载的安装包或误报最新。
   if(!stopped&&state.kind==='checking')set(idle);
   if(!stopped&&requested)failure(requested);
  }).finally(()=>{
   requested=undefined;
   checking=undefined;
   schedule(Math.max(0,automaticDue-clock()));
  });
  return checking;
 }
 async function manual(win=BrowserWindow.getFocusedWindow()){
  if(!enabled||!suffix){report(win,{kind:'dev-skipped'});return;}
  if(state.kind==='update-downloaded'){
   report(win,{kind:'ready',version:target.version});
   return;
  }
  return check(win);
 }
 async function download(automatic){
  if(transfer)return transfer.promise;
  if(!target||state.kind!=='update-available')throw Error('No update to download');
  const release=target,controller=new AbortController();
  const seq=++revision;
  paused=undefined;
  let last=-1;
  const progress=bytes=>{
   if(seq!==revision||controller.signal.aborted)return;
   const percent=Math.min(99,Math.floor(100*bytes/release.bytes));
   if(percent===last)return;
   last=percent;
   show('download-progress',{progress:String(percent),totalBytes:release.bytes,transferredBytes:bytes});
  };
  progress(0);
  const promise=downloadRelease({root,release,signal:controller.signal,progress,
   createSession:()=>session.fromPartition('natsum-update-'+randomUUID(),{cache:false}),
  }).then(()=>{
   if(seq===revision&&!controller.signal.aborted)show('update-downloaded');
  },()=>{
   if(seq!==revision||controller.signal.aborted)return;
   paused=release.version;
   show('update-available');
   if(!automatic)failure(BrowserWindow.getFocusedWindow());
  }).finally(()=>{if(transfer?.controller===controller)transfer=null;});
  transfer={controller,promise};
  return promise;
 }
 async function cancel(){
  if(!transfer)return;
  revision++;
  paused=target.version;
  transfer.controller.abort();
  await transfer.promise;
  show('update-available');
 }
 async function skip(version){
  if(!target||target.version!==version||!['update-available','download-progress'].includes(state.kind))
   throw Error('Not the displayed Natsum version');
  revision++;
  const prefs=await settings.get();
  await settings.update({skippedElectronUpdateVersions:{...prefs.skippedElectronUpdateVersions,stable:version}});
  await cancel();
  target=null;
  set(idle);
 }
 function systemInstaller(){
  return target.name.endsWith('.deb')||platform==='darwin'&&process.resourcesPath!=='/Applications/Natsum.app/Contents/Resources';
 }
 async function install(){
  if(revealing)return revealing;
  if(!target||state.kind!=='update-downloaded')throw Error('No installer ready');
  const seq=++revision;
  show('update-downloaded',{installVerification:{kind:'verifying'}});
  revealing=verifiedInstaller(root,target).then(async path=>{
   if(!path||seq!==revision||stopped)throw Object.assign(Error('Installer missing or changed'),{invalid:true});
   if(installer&&!systemInstaller()){
    const idleNow=await installer.idle();
    if(seq!==revision||stopped)throw Error('更新状态已变更');
    if(!idleNow){
     // The native dialog has already confirmed a deferred installation.
     // Leave the worker and its windows running until a normal idle exit.
     installOnExit=target;
     opened=target.version;
     target=null;
     set(idle);
     return;
    }
    installOnExit=undefined;
    requestedRestart=target;
    show('update-downloaded');
    setImmediate(()=>{if(!stopped&&seq===revision)app.quit();});
    return;
   }
   if(installer){
    const error=await shell.openPath(path);
    if(error)throw Error(error);
   }else shell.showItemInFolder(path);
   opened=target.version;
   target=null;
   set(idle);
  }).catch(error=>{
   if(seq===revision)show(error.invalid?'update-available':'update-downloaded');
   throw error;
  }).finally(()=>{revealing=null;});
  return revealing;
 }
 return {initialize,check,manual,stop};
}
