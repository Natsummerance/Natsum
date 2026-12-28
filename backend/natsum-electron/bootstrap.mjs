// Product entry: original Main + original Window Host over one canonical native
// owner. Launch with the locked Electron runtime, never ordinary node.
import {app,session} from 'electron';
import {access,mkdir,readFile} from 'node:fs/promises';
import {writeFileSync} from 'node:fs';
import {join,resolve} from 'node:path';
import {homedir} from 'node:os';
import {connectNatsumElectronOwner,natsumElectronOwnerFromEnvironment} from './owner-transport.mjs';
import {installSourceDependencyResolution} from './dependency-resolution.mjs';
import {bundledGitEnvironment} from './host-platform.mjs';

const fixture=process.env.NATSUM_ELECTRON_OWNER_FIXTURE;
if(fixture&&(!resolve(fixture).includes('natsum-electron-owner-')||resolve(fixture)!==fixture))throw Error('Invalid isolated Electron fixture profile');
if(fixture){
 const failure=error=>{writeFileSync(join(fixture,'failure.json'),JSON.stringify({error:String(error),stack:error?.stack})+'\n');app.exit(1);};
 process.on('uncaughtException',failure);process.on('unhandledRejection',failure);
 app.setActivationPolicy?.('accessory');
}
const state=resolve(process.env.NATSUM_ELECTRON_DATA_ROOT??join(app.getPath('appData'),'Natsum'));
let managedOwner,owner;
if(fixture&&process.env.NATSUM_ELECTRON_OWNER_CONTEXT){owner=natsumElectronOwnerFromEnvironment();await owner.verify();}
else{
 const explicit=process.env.NATSUM_ELECTRON_OWNER_FILE;
 if(explicit)owner=await connectNatsumElectronOwner(resolve(explicit));
 else{
  const {acquireNatsumSourceOwner}=await import('../natsum-source-server/owner-runtime.mjs');
  managedOwner=await acquireNatsumSourceOwner({serverRoot:state,env:{...process.env,NATSUM_SOURCE_STATE_DIR:state}});
  for(const file of [join(state,'features/source-owner.json'),join(homedir(),'.natsum/features/source-owner.json')]){
   try{await access(file);}catch{continue;}
   const selected=await connectNatsumElectronOwner(file);
   if(selected.context.ownerPid===managedOwner.ownerPid&&selected.context.origin===managedOwner.origin){owner=selected;break;}
  }
  if(!owner)throw Error('The canonical Natsum owner did not publish its verified private receipt');
 }
}
// A browser with no native login is explicitly anonymous, rather than silently
// taking an account used by a different window or another desktop shell.
owner.bindAccountCookie('');
globalThis[Symbol.for('natsum.electron.private-owner')]=owner;
process.env.NATSUM_ELECTRON_OWNER_CONTEXT=owner.childEnvironment().NATSUM_ELECTRON_OWNER_CONTEXT;
for(const key of Object.keys(process.env))if(key.startsWith('GLOOM_'))delete process.env[key];
if(app.isPackaged)Object.assign(process.env,bundledGitEnvironment(resolve(import.meta.dirname,'../../runtime/deps/git')));
delete process.env.ELECTRON_RENDERER_URL;
Object.assign(process.env,{GLOOM_DATA_BASE_DIR:owner.context.profile,GLOOM_DESKTOP_HOME_DIR:owner.context.profile,
 GLOOM_DESKTOP_APPLICATION_NAME:'Natsum',GLOOM_BASE_URL:'https://ai.iphone5.cn',
 GLOOM_DISABLE_FIXED_REMOTE_DEBUGGING_PORT:'1',
 GLOOM_BUILTIN_PROVIDER_CONFIG_FILE:resolve(import.meta.dirname,'../natsum-core/src/provider-builtin.json'),
 GLOOM_CREDENTIAL_SECRET_FILE:join(owner.context.profile,'.gloom/v2/credential-secret')});
for(const name of ['userData','sessionData','logs']){
 const path=fixture?join(fixture,name):join(state,'electron',name);await mkdir(path,{recursive:true,mode:0o700});app.setPath(name,path);
}
process.env.GLOOM_DESKTOP_USER_DATA_DIR=app.getPath('userData');process.env.GLOOM_DESKTOP_SESSION_DATA_DIR=app.getPath('sessionData');
app.setName('Natsum');
installSourceDependencyResolution();
const ports=await import('./original-runtime-ports.mjs');
let revision=0,cookieSync=Promise.resolve();
const syncCookies=()=>{
 cookieSync=cookieSync.then(async()=>{
  const matches=await session.defaultSession.cookies.get({url:owner.context.origin,name:'natsum_deeksuck_session'});
  if(matches.length>1)throw Error('Ambiguous native browser account cookie');
  const cookie=matches[0]?'natsum_deeksuck_session='+matches[0].value:'';
  ports.updateNatsumMainAccountCookie(cookie,++revision);
 });return cookieSync;
};
globalThis[Symbol.for('natsum.electron.account-ready')]=app.whenReady().then(async()=>{
 if(fixture)app.dock?.hide();
 await syncCookies();
 session.defaultSession.cookies.on('changed',(_event,cookie)=>{
  if(cookie.name==='natsum_deeksuck_session')void syncCookies().catch(error=>process.emitWarning('Natsum account binding failed: '+error.message));
 });
});
const renderer=await fetch(new URL('/assets/electron/natsum.html',owner.context.origin),{signal:AbortSignal.timeout(5000)});
if(!renderer.ok){await managedOwner?.release();throw Object.assign(Error('The canonical Natsum owner needs the matching Electron renderer assets; it was left running unchanged'),{code:'natsum_electron_renderer_missing'});}
await renderer.body?.cancel();
if(fixture){
 // The harness owns only this process. The test parent owns the isolated HTTP
 // backend and performs its own explicit teardown after the proof is written.
 app.once('before-quit',()=>{writeFileSync(join(fixture,'main-exit.json'),JSON.stringify({canonicalOwnerStopped:false})+'\n');});
}
else if(managedOwner?.owned)app.once('will-quit',event=>{
 event.preventDefault();void managedOwner.release().finally(()=>app.exit(0));
});
// Opt-in installation smoke check. No page content or account data is captured.
if(!fixture&&process.argv.includes('--check-window')){
 app.on('browser-window-created',(_event,window)=>{
  const contents=window.webContents;
  contents.once('did-finish-load',()=>{
   if(!contents.getURL().startsWith(owner.context.origin+'/assets/electron/natsum.html'))return;
   let attempts=0;
   const timer=setInterval(async()=>{
    if(contents.isDestroyed()||++attempts>240){clearInterval(timer);return;}
    const stateReady=await contents.executeJavaScript(`Boolean(
      window.gloom && window.gloomPluginSandbox && window.__NATSUM_MAC_DESKTOP__ === ${process.platform==='darwin'} &&
      !window.require && document.querySelector('#root > *') && !document.querySelector('.natsum-wait') &&
      (document.querySelector('[contenteditable="true"]') || document.querySelector('input[type=password]'))
    )`).catch(()=>false);
    if(stateReady){clearInterval(timer);writeFileSync(join(state,'window-check'),'ready');}
   },300);
  });
 });
}
if(fixture&&process.env.NATSUM_ELECTRON_PRODUCT_PROBE==='1')await import('./product-probe.mjs');
await import('./dist/main/index.js');
