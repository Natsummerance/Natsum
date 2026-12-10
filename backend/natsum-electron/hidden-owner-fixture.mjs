// Engineering fixture only: real original owners in a hidden, isolated Electron
// window. This is not the Natsum product Main/Host bootstrap.
import {app,BrowserWindow,protocol,session} from 'electron';
import {strict as assert} from 'node:assert';
import {join,resolve} from 'node:path';
import {writeFile,mkdir} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {installSourceDependencyResolution} from './dependency-resolution.mjs';

const profile=process.env.NATSUM_ELECTRON_OWNER_FIXTURE;
if(!profile||resolve(profile)!==profile||!profile.includes('natsum-electron-owner-'))throw Error('Isolated engineering profile required');
const fail=async error=>{await writeFile(join(profile,'failure.json'),JSON.stringify({error:String(error),stack:error?.stack})+'\n');app.exit(1);};
process.on('uncaughtException',fail);process.on('unhandledRejection',fail);
for(const name of ['userData','sessionData','logs']){const directory=join(profile,name);await mkdir(directory,{recursive:true});app.setPath(name,directory);}
app.setName('Natsum Owner Fixture');
app.disableHardwareAcceleration();
installSourceDependencyResolution();
await writeFile(join(profile,'stage.txt'),'import-original-main-owners');
const owners=await import('./dist/main/original-owners.mjs');
await writeFile(join(profile,'stage.txt'),'wait-app-ready');
protocol.registerSchemesAsPrivileged([owners.PLUGIN_SANDBOX_PRIVILEGED_SCHEME]);
let externalRequests=0;
app.on('session-created',value=>value.webRequest.onBeforeSendHeaders({urls:['http://*/*','https://*/*','ws://*/*','wss://*/*']},(_request,callback)=>{externalRequests++;callback({cancel:true});}));
// Main ESM evaluation must finish before Electron emits ready. Awaiting ready
// at module top level would hold that evaluation open indefinitely.
void app.whenReady().then(async()=>{
await writeFile(join(profile,'stage.txt'),'install-original-sandbox');
app.dock?.hide();
const errors=[],logs=[];
const sandbox=owners.installPluginSandboxHost({
 preloadPath:fileURLToPath(new URL('./dist/preload/pluginSandbox.cjs',import.meta.url)),
 rendererDir:fileURLToPath(new URL('./dist/sandbox-renderer/',import.meta.url)),
 aliasDir:fileURLToPath(new URL('./dist/plugin-sandbox/',import.meta.url)),
 logger:{warn:(...args)=>logs.push(args.map(String).join(' '))},
});
const owner=new BrowserWindow({show:false,width:420,height:360,webPreferences:{
 preload:fileURLToPath(new URL('./dist/preload/index.cjs',import.meta.url)),
 nodeIntegration:false,contextIsolation:true,sandbox:true,webSecurity:true,webviewTag:true,
}});
owner.webContents.on('preload-error',(_event,_path,error)=>errors.push(String(error)));
const html=join(profile,'owner.html');
await writeFile(html,'<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src \'self\'; style-src \'self\' \'unsafe-inline\'"><title>Isolated owner fixture</title><body>Fixture</body>');
try{
 await owner.loadFile(html);
 const bridge=await owner.webContents.executeJavaScript('({gloom:typeof window.gloom,functions:Object.values(window.gloom??{}).filter(value=>typeof value==="function").length,node:typeof window.require,owner:typeof window.gloomPluginSandbox?.getOwnerWebContentsId})');
 assert.equal(bridge.gloom,'object');assert.equal(bridge.node,'undefined');assert.equal(bridge.owner,'function');assert(bridge.functions>100);
 assert.equal(await owner.webContents.executeJavaScript('window.gloomPluginSandbox.getOwnerWebContentsId()'),owner.webContents.id);
 const input={contentKind:'extension',pluginId:'synthetic-owner-fixture',scopeId:'extension-view:synthetic',workspacePath:join(profile,'workspace'),
  ownerWebContentsId:owner.webContents.id,instance:{runtimeId:'fixture-runtime',generation:1,appIdentity:'a'.repeat(64),token:'synthetic-fixture-token'},
  html:'<!doctype html><html><body><p id="proof">Original sandbox owner</p></body></html>'};
 const handle=sandbox.registerFromHost(input);
 assert.deepEqual(sandbox.registerFromHost(input),handle);
 const preferences={},params={src:handle.shellUrl,partition:handle.partition,nodeintegration:'true',disablewebsecurity:'true'};
 const decision=sandbox.configureGuest({webPreferences:preferences,params,ownerWebContentsId:owner.webContents.id});
 assert.equal(decision.ok,true);assert.equal(preferences.sandbox,true);assert.equal(preferences.contextIsolation,true);assert.equal(preferences.nodeIntegration,false);assert.equal(preferences.webSecurity,true);assert.equal(params.nodeintegration,undefined);
 assert.equal(sandbox.configureGuest({webPreferences:{},params:{src:handle.shellUrl,partition:handle.partition},ownerWebContentsId:owner.webContents.id+1}).reason,'owner-mismatch');
 const pluginReady=new Promise((resolve,reject)=>{
  owner.webContents.once('did-attach-webview',(_event,guest)=>{
   guest.on('did-fail-load',(_event,code,message,url)=>reject(Error('Sandbox load '+code+' '+message+' '+url)));
   guest.on('did-frame-finish-load',async(_event,isMainFrame)=>{
    if(isMainFrame)return;
    try{
     const frame=guest.mainFrame.frames.find(value=>value.url.startsWith('gloom-sandbox://plugin-'));
     if(frame)resolve(await frame.executeJavaScript('({proof:document.getElementById("proof")?.textContent,node:typeof require,alias:typeof window.gloom})'));
    }catch(error){reject(error);}
   });
   sandbox.attachGuest({guest,hostWebContents:owner.webContents,sandboxId:handle.sandboxId});
  });
 });
 owner.webContents.on('will-attach-webview',(event,webPreferences,params)=>{
  const decision=sandbox.configureGuest({webPreferences,params,ownerWebContentsId:owner.webContents.id});
  if(!decision.ok)event.preventDefault();
 });
 await owner.webContents.executeJavaScript(`(()=>{const guest=document.createElement('webview');guest.src=${JSON.stringify(handle.shellUrl)};guest.partition=${JSON.stringify(handle.partition)};document.body.appendChild(guest)})()`);
 const plugin=await pluginReady;
 assert.equal(plugin.proof,'Original sandbox owner');assert.equal(plugin.node,'undefined');assert.equal(plugin.alias,'object');
 await owner.webContents.executeJavaScript(`window.gloomPluginSandbox.disposeSandbox(${JSON.stringify(handle.sandboxId)},${handle.initId})`);
 assert.equal(sandbox.configureGuest({webPreferences:{},params:{src:handle.shellUrl,partition:handle.partition},ownerWebContentsId:owner.webContents.id}).reason,'unknown-sandbox');
 assert.deepEqual(errors,[]);assert.equal(externalRequests,0);
 await writeFile(join(profile,'result.json'),JSON.stringify({bridge,sandbox:{originalRegistry:true,originalGuest:true,originalAlias:true,ownerMismatchRejected:true,disposed:true},externalRequests,preloadErrors:errors,mainBootstrapConnected:false})+'\n');
}catch(error){
 await writeFile(join(profile,'failure.json'),JSON.stringify({error:String(error),stack:error.stack,errors,logs,externalRequests})+'\n');
 process.exitCode=1;
}finally{
 owner.destroy();
 app.quit();
}
});
