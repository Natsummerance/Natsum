// Windows-only adapter. Keep folder selections in Main, never accept a path
// supplied by web content. The Python helper owns all moves and checksums.
import {app, BrowserWindow, dialog, ipcMain, shell} from 'electron';
import {existsSync} from 'node:fs';
import {join, resolve} from 'node:path';
import {spawn} from 'node:child_process';

const resources=process.resourcesPath;
const pointer=join(process.env.LOCALAPPDATA,'Natsum.Desktop');

function locations(command,choices={}){
 return new Promise((resolve,reject)=>{
  const proc=spawn(join(resources,'python/python.exe'),['-I','-B','-X','utf8',join(resources,'windows_locations.py'),command],
   {cwd:resources,windowsHide:true,stdio:['pipe','pipe','ignore']});
  let json='';
  proc.on('error',reject);
  proc.stdout.on('data',b=>{if(json.length<65536)json+=b});
  proc.once('close',code=>{
   try{
    if(code!==0)throw Error('目录服务不可用');
    const view=JSON.parse(json);
    if(view.error)throw Error(view.error);
    resolve(view);
   }catch(error){reject(error)}
  });
  proc.stdin.on('error',reject);
  proc.stdin.end(JSON.stringify(choices));
 });
}

function shortcut(binary){
 const path=join(app.getPath('appData'),'Microsoft/Windows/Start Menu/Programs/Natsum.lnk');
 return shell.writeShortcutLink(path,'create',{target:binary,cwd:resolve(binary,'..'),icon:binary,iconIndex:0});
}

export async function beforeWindowsStart(){
 if(!existsSync(join(pointer,'pending.json')))return false;
 // relaunch() waits for this executable to exit. Wait for the previous local
 // worker to release its own files too. Never kill a detached conversation.
 await app.whenReady();
 try{
  const view=await locations('apply');
  if(!view.moved)return false;
  const exe=join(view.current.application,'Natsum.exe');
  if(exe.toLowerCase()===process.execPath.toLowerCase())return false;
  process.chdir(view.current.application);
  if(!shortcut(exe))dialog.showErrorBox('开始菜单未更新',exe);
  app.relaunch({execPath:exe,args:[]});
  app.exit(0);
  return true;
 }catch(error){
  dialog.showErrorBox('未移动，仍使用原目录',error.message);
  return false;
 }
}

export function bindWindowsStorage(origin){
 const choices=new WeakMap();
 let saving=false;
 ipcMain.handle('natsum:storage',async(event,op,key)=>{
  const wc=event.sender;
  if(!event.senderFrame||event.senderFrame!==wc.mainFrame)return;
  const url=new URL(wc.getURL());
  if(url.origin!==origin||url.pathname!=='/assets/electron/natsum.html')return;
  const window=BrowserWindow.fromWebContents(wc);
  if(!window||window.isDestroyed()||saving)return;
  const previous=choices.get(wc)??{};
  try{
   if(op==='get'){
    choices.delete(wc);
    return await locations('get');
   }
   if(op==='pick'||op==='undo'){
    if(!['application','data','plugins'].includes(key))return;
    const selections={...previous};
    if(op==='pick'){
     const choice=await dialog.showOpenDialog(window,{properties:['openDirectory','createDirectory']});
     if(choice.canceled||!choice.filePaths[0])return;
     selections[key]=choice.filePaths[0];
    }else delete selections[key];
    if(wc.isDestroyed()||event.senderFrame!==wc.mainFrame)return;
    const preview=await locations('preview',selections);
    choices.set(wc,selections);
    return {...preview,edited:Object.keys(selections)};
   }
   if(op!=='apply'||!Object.keys(previous).length)return;
   saving=true;
   try{
    const activity=await fetch(origin+'/natsum-files/v1/natsum/platform',{method:'POST',
     headers:{Origin:origin,'Content-Type':'application/json','X-Natsum-Intent':'1'},
     body:JSON.stringify({method:'getDesktopSessionActivity',args:[]}),signal:AbortSignal.timeout(8000)});
    if(!activity.ok||(await activity.json()).value?.runningAgentSessionCount!==0)throw Error('请等待当前任务结束');
    const view=await locations('queue',previous);
    if(!view.available)throw Error('安装目录不可用');
    app.relaunch({args:[]});
    app.quit();
    return view;
   }catch(error){saving=false;throw error}
  }catch(error){return {error:error.message}}
 });
 if(existsSync(join(pointer,'previous.json'))){
  app.once('browser-window-created',(_event,win)=>{
   win.webContents.once('did-finish-load',()=>{
    if(!win.webContents.getURL().startsWith(origin+'/assets/electron/natsum.html'))return;
    // The new runtime has already validated both archives and the source
    // receipt. Retire files only after a real window can be loaded.
    if(shortcut(process.execPath))void locations('finish').catch(error=>console.error('Natsum storage:',error.message));
   });
  });
 }
}
