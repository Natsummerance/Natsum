// Only the trusted Main process can prepare a shutdown handoff. The owner
// confirms no active conversations and no other workspace remains attached.
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {join} from 'node:path';
import {verifiedInstaller} from './update-download.mjs';

export const updateExit = Symbol.for('natsum.desktop.safeUpdate');

export async function handoff({root,target,restart,platform=process.platform,
 resources=process.resourcesPath,launch=spawn,pid=process.pid}){
 const path=await verifiedInstaller(root,target);
 if(!path)throw Error('Installer changed');
 let command,args;
 if(platform==='win32' && target.name.endsWith('-Windows-x64-Setup.exe')){
  command=path;
  args=['/S','/NATSUM_UPDATE_PID='+pid,...(restart?['/NATSUM_REOPEN=1']:[])];
 }else if(platform==='darwin'&&target.name.endsWith('.dmg')||
          platform==='linux'&&target.name.endsWith('-linux-amd64.tar.gz')){
  command=join(resources,'python/bin/python3.13');
  args=['-I','-B','-X','utf8','-c',
   'import sys;sys.path.insert(0,sys.argv[1]);from install_cached import apply;apply(*sys.argv[2:])',
   join(resources,'core.zip/backend/natsum-service'),resources,root,target.name,target.version,
   target.sha256,String(target.bytes),String(pid),restart?'1':'0'];
 }else throw Error('Unsupported installer');
 const processHandle=launch(command,args,{cwd:root,detached:true,stdio:'ignore',windowsHide:true});
 await once(processHandle,'spawn');
 processHandle.unref();
}
