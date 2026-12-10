// Explicit integration fixture, not a product Main bootstrap.
import {app,BrowserWindow,protocol,utilityProcess} from 'electron';
import {mkdir,writeFile} from 'node:fs/promises';
import {join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {strict as assert} from 'node:assert';
import {installSourceDependencyResolution} from './dependency-resolution.mjs';
const profile=process.env.NATSUM_ELECTRON_OWNER_FIXTURE;
if(!profile||resolve(profile)!==profile||!profile.includes('natsum-electron-owner-'))throw Error('Isolated Electron fixture profile required');
const fail=async error=>{await writeFile(join(profile,'failure.json'),JSON.stringify({error:String(error),stack:error?.stack})+'\n');app.exit(1);};
process.on('uncaughtException',fail);process.on('unhandledRejection',fail);
for(const name of ['userData','sessionData','logs']){await mkdir(join(profile,name),{recursive:true});app.setPath(name,join(profile,name));}
app.setName('Natsum Extension Owner Fixture');app.disableHardwareAcceleration();
installSourceDependencyResolution();
const {createExtensionHostSupervisor,installPluginSandboxHost,PLUGIN_SANDBOX_PRIVILEGED_SCHEME}=await import('./dist/main/original-owners.mjs');
protocol.registerSchemesAsPrivileged([PLUGIN_SANDBOX_PRIVILEGED_SCHEME]);
void app.whenReady().then(async()=>{
 app.dock?.hide();
 const owner=new BrowserWindow({show:false,webPreferences:{sandbox:true,contextIsolation:true,nodeIntegration:false,webSecurity:true}});
 const sandbox=installPluginSandboxHost({preloadPath:fileURLToPath(new URL('./dist/preload/pluginSandbox.cjs',import.meta.url)),rendererDir:fileURLToPath(new URL('./dist/sandbox-renderer/',import.meta.url)),aliasDir:fileURLToPath(new URL('./dist/plugin-sandbox/',import.meta.url))});
 const logs=[];
 const supervisor=createExtensionHostSupervisor({logger:{info:(...args)=>logs.push(args.map(String).join(' ')),warn:(...args)=>logs.push(args.map(String).join(' ')),error:(...args)=>logs.push(args.map(String).join(' '))}});
 const host=utilityProcess.fork(fileURLToPath(new URL('./extension-window-fixture.mjs',import.meta.url)),[],{env:{...process.env},stdio:'pipe'});
 let errors='';host.stderr?.on('data',value=>{errors+=String(value);});host.stdout?.on('data',value=>{errors+=String(value);});
 supervisor.trackWindowHost(host);
 const generations=[];
 const ready=new Promise((resolve,reject)=>{
  host.on('message',message=>{
   if(message.type==='fixture-error'){reject(Error(message.error+'\n'+message.stack));return;}
   if(message.type==='plugin-sandbox-register-request'){
    const {type,requestId,...input}=message;
    try{const handle=sandbox.registerFromHost({...input,ownerWebContentsId:owner.webContents.id});host.postMessage({type:'plugin-sandbox-register-result',requestId,ok:true,...handle});}
    catch(error){host.postMessage({type:'plugin-sandbox-register-result',requestId,ok:false,error:String(error)});}
   }
   if(message.type==='fixture-generation'){
    generations.push(message);
    if(message.gen===1)host.postMessage({type:'fixture-reload'});
    if(message.gen===2)resolve();
   }
  });
  host.once('exit',code=>reject(Error('Window Host exited before completion '+code+' '+errors)));
 });
 try{
  await ready;assert.deepEqual(generations.map(value=>value.gen),[1,2]);
  await supervisor.dispose();
  const stopped=new Promise(resolve=>host.once('exit',resolve));host.postMessage({type:'fixture-dispose'});
  assert.equal(await stopped,0);
  await writeFile(join(profile,'result.json'),JSON.stringify({generations,originalSupervisor:true,originalExtensionHost:true,originalWindowHostFactories:true,disposed:true,mainBootstrapConnected:false})+'\n');
 }catch(error){await writeFile(join(profile,'failure.json'),JSON.stringify({error:String(error),stack:error?.stack,logs,errors})+'\n');host.kill();process.exitCode=1;}
 finally{await supervisor.dispose();owner.destroy();app.quit();}
});
