import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {dirname,isAbsolute,win32} from 'node:path';
import {stat} from 'node:fs/promises';
import {windowsFilePath} from './native-paths.mjs';

// Mirror Gloom's file-open-apps/executableOpenGuard.ts on the web/CLI
// fallback. Only the desktop IPC path can display the native confirmation.
const executableTypes={
 darwin:new Set('app command tool terminal scpt scptd applescript workflow action pkg mpkg fileloc inetloc webloc mobileconfig jar osax prefpane'.split(' ')),
 win32:new Set('exe com bat cmd ps1 psm1 vbs vbe js jse wsf wsh hta lnk url scr pif msi msp reg cpl inf appref-ms settingcontent-ms jar'.split(' ')),
 linux:new Set('desktop sh run appimage jar'.split(' ')),
};
export function needsDesktopConfirmation(path,platform){
 const name=win32.basename(path).normalize('NFKC').trim().toLowerCase(),dot=name.lastIndexOf('.');
 return dot>=0&&executableTypes[platform]?.has(name.slice(dot+1));
}

// ShellExecute via our embedded Python. Paths/URLs are arguments, never cmd
// or PowerShell source. In particular, '&' in a URL remains part of the URL.
const startWindows=[
 'import os,sys',
 'action,target=sys.argv[1:]',
 'if action=="reveal":',
 `    os.startfile(os.path.join(os.environ["SYSTEMROOT"],"explorer.exe"),arguments='/select,"'+target+'"')`,
 'elif action=="folder": os.startfile(target,"explore")',
 'else: os.startfile(target)',
].join('\n');

export async function openDesktopTarget(method,value,{
 ownedPath,platform=process.platform,env=process.env,launch=promisify(execFile),inspect=stat,
}={}){
 if(typeof value!=='string'||!value||value.includes('\0'))throw Error('Invalid open target');
 const external=method==='openExternal',reveal=method==='openInFileManager';
 const windows=platform==='win32',wsl=platform==='linux'&&env.WSL_DISTRO_NAME;
 let target,folder=false;
 if(external){
  const url=new URL(value);
  if(!['https:','http:'].includes(url.protocol)||url.username||url.password)throw Error('Unsupported URL');
  target=url.href;
 }else{
  if(!reveal&&method!=='openExternalFile')throw Error('Invalid open action');
  target=await ownedPath(value);
  if(windows)target=windowsFilePath(target);
  else if(!isAbsolute(target))throw Error('Absolute local path required');
  const info=await inspect(target);
  folder=info.isDirectory();
  if(!folder&&!info.isFile())throw Error('Unsupported file type');
  if(!reveal&&(needsDesktopConfirmation(target,wsl?'win32':platform)||
      platform==='linux'&&!folder&&(info.mode&0o111)))
   throw Error('请在 Natsum 桌面端确认打开可执行文件');
 }
 const options={timeout:10000,windowsHide:true};
 if(windows){
  if(!env.NATSUM_PYTHON||!win32.isAbsolute(env.NATSUM_PYTHON))throw Error('Embedded Windows file handler unavailable');
  await launch(env.NATSUM_PYTHON,['-I','-B','-X','utf8','-c',startWindows,reveal?(folder?'folder':'reveal'):'open',target],options);
 }else if(platform==='darwin'){
  const flags=reveal?(folder?['-a','Finder']:['-R']):[];
  await launch('/usr/bin/open',[...flags,'--',target],options);
 }else if(wsl&&!external){
  const result=await launch('wslpath',['-w',target],{timeout:3000});
  const path=windowsFilePath(result.stdout.trim());
  await launch('explorer.exe',reveal&&!folder?['/select,',path]:[path],options);
 }else{
  // Electron handles selection on native desktops. On a Linux web host
  // xdg-open and gio open a directory without launching its selected file.
  const destination=reveal&&!folder?dirname(target):target;
  try{await launch('xdg-open',[destination],options);}
  catch(error){if(error.code!=='ENOENT')throw error;await launch('gio',['open',destination],options);}
 }
 return {success:true};
}
