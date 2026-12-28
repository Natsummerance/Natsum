// 独立 Electron 场景。在临时 HOME 中运行已有 Electron 和原生 preload。仅回环测试字节，
// 没有产品会话、正式站请求、启动服务、实际安装包或真实系统交接。
const assert=require('node:assert/strict');
const {createHash}=require('node:crypto');
const {spawn}=require('node:child_process');
const {createRequire}=require('node:module');
const {createServer}=require('node:http');
const {readFile,mkdir,mkdtemp,realpath,rm}=require('node:fs/promises');
const {resolve,join}=require('node:path');
const {tmpdir}=require('node:os');
const {setTimeout:delay}=require('node:timers/promises');
const root=resolve(__dirname,'..');
const bytes=Buffer.from('Natsum local update transport check');
const name='Natsum-0.2.19-macOS-arm64.dmg';

async function run(){
 const {natsumOriginalDesktopPlatformPlugin}=await import('../backend/natsum-electron/renderer-plugin.mjs');
 const frontend=resolve(root,'frontend/gloom-app');
 const esbuild=createRequire(resolve(frontend,'package.json'))('esbuild');
 const plugin=natsumOriginalDesktopPlatformPlugin();
 const renderer=await esbuild.build({absWorkingDir:frontend,bundle:true,write:false,loader:{'.css':'empty'},format:'esm',platform:'browser',target:'chrome145',logLevel:'silent',jsx:'automatic',tsconfig:'packages/ui/tsconfig.json',
  define:{'import.meta.env.DEV':'false','import.meta.env.PROD':'true','process.env.NODE_ENV':'"production"'},
  plugins:[{name:'natsum-updates-renderer',setup(build){
   build.onResolve({filter:/^@gloom\/ui$/},()=>({path:resolve(frontend,'packages/ui/src/lib/armsCustomEventObservability.ts')}));
   build.onLoad({filter:/(natsum-native-platform|i18n\/locales\/[^/]+)\.ts$/},async args=>{
     const code=await readFile(args.path,'utf8');return {contents:plugin.transform(code,args.path)?.code??code,loader:'ts'};
   });
  }}],
  stdin:{loader:'tsx',resolveDir:frontend,contents:[
  'import {useEffect,useState} from "react";',
  'import {createRoot} from "react-dom/client";',
  'import {GloomIntlProvider} from "./packages/ui/src/i18n/IntlProvider.tsx";',
  'import {TooltipProvider} from "./packages/ui/src/components/ui/tooltip.tsx";',
  'import {UpdateStatusButton} from "./packages/ui/src/UpdateStatusButton.tsx";',
  'import {createNatsumNativePlatform} from "./packages/web/src/natsum-native-platform.ts";',
  'const platform=createNatsumNativePlatform({});',
  'function Fixture(){ const [state,set]=useState(null);',
  ' useEffect(()=>{const dispose=platform.onUpdateStateChanged(set);platform.getUpdateState().then(value=>{set(value);document.getElementById("app").dataset.ready="1";});return dispose;},[]);',
  ' return <GloomIntlProvider initialLocale="zh-CN"><TooltipProvider><UpdateStatusButton platform={platform} version={null} updateState={state}/></TooltipProvider></GloomIntlProvider>;',
  '} createRoot(document.getElementById("app")).render(<Fixture/>);',
  ].join('\n')}}).catch(error=>{throw error;});
 console.log('Renderer bytes:',renderer.outputFiles[0].contents.length);
 const electron=process.env.NATSUM_TEST_ELECTRON??join(root,'runtime/deps/electron/darwin-arm64/Electron.app/Contents/MacOS/Electron');
 const home=await realpath(await mkdtemp(join(tmpdir(),'natsum-update-native-')));
 const server=createServer((req,res)=>{
  if(req.url==='/'){
   res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'});
   return res.end('<!doctype html><div id="app"></div><script type="module" src="/renderer.js"></script>');
  }
  if(req.url==='/renderer.js'){
   res.writeHead(200,{'Content-Type':'text/javascript'});
   return res.end(renderer.outputFiles[0].contents);
  }
  if(req.url==='/sample'){
   res.writeHead(200,{'Content-Length':bytes.length,'Content-Type':'application/octet-stream',
    'Content-Disposition':'attachment; filename="'+name+'"'});
   res.write(bytes.subarray(0,5));setTimeout(()=>res.end(bytes.subarray(5)),500);return;
  }
  res.writeHead(404);res.end();
 });
 try{
  await mkdir(join(home,'userData'));
  await mkdir(join(home,'sessionData'));
  await new Promise((ok,fail)=>server.once('error',fail).listen(0,'127.0.0.1',ok));
  const child=spawn(electron,['--disable-background-networking','--disable-component-update','--disable-sync','--disable-breakpad',
   '--no-first-run','--user-data-dir='+join(home,'userData'),__filename],{
   cwd:root,stdio:'inherit',timeout:30000,env:{
    PATH:process.env.PATH,HOME:home,CFFIXED_USER_HOME:home,TMPDIR:home,LANG:'zh_CN.UTF-8',
    XDG_CACHE_HOME:home,XDG_CONFIG_HOME:home,XDG_DATA_HOME:home,NATSUM_TEST_PORT:String(server.address().port),
   },
  });
  const status=await new Promise((ok,fail)=>child.once('error',fail).once('close',ok));
  assert.equal(status,0,'isolated Electron update fixture failed');
 }finally{
  server.closeAllConnections();
  server.close();
  await rm(home,{recursive:true,force:true});
 }
}
async function shell(){
 const {app,BrowserWindow,ipcMain,powerMonitor,session}=require('electron');
 const origin='http://127.0.0.1:'+Number(process.env.NATSUM_TEST_PORT);
 const home=process.env.HOME;
 assert.ok(home.includes('natsum-update-native-')&&process.env.NATSUM_TEST_PORT);
 for(const path of ['userData','sessionData'])app.setPath(path,join(home,path));
 app.dock?.hide();
 await app.whenReady();
 assert.ok(app.getPath('userData').startsWith(home));
 session.defaultSession.webRequest.onBeforeRequest((details,callback)=>callback({cancel:!details.url.startsWith(origin+'/')}));
 const {createNatsumUpdates}=await import('../backend/natsum-electron/update-controller.mjs');
 const channels={DownloadUpdate:'gloom:download-update',CancelUpdateDownload:'gloom:cancel-update-download',
  SkipUpdateVersion:'gloom:skip-update-version',QuitAndInstallUpdate:'gloom:quit-and-install-update',UpdateCheckResult:'gloom:update-check-result'};
 const window=new BrowserWindow({show:false,webPreferences:{contextIsolation:true,nodeIntegration:false,sandbox:true,
  preload:join(root,'backend/natsum-electron/dist/preload/index.cjs')}});
 const states=[],revealed=[],errors=[];
 window.webContents.on('console-message',details=>{if(details.level==='error')errors.push(details.message.slice(0,320));});
 const owner=createNatsumUpdates({channels,app,BrowserWindow,ipcMain,powerMonitor,session,enabled:true,current:'0.2.18',
  shell:{showItemInFolder:p=>revealed.push(p)},root:home,platform:'darwin',arch:'arm64',
  isTrusted:url=>url===origin+'/',publish:state=>{
   states.push(state.kind);
   window.webContents.send('gloom:update-state-changed',state);
  },
  check:async()=>({name,version:'0.2.19',bytes:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex'),urls:[origin+'/sample']}),
 });
 ipcMain.handle('gloom:get-update-state',()=>({kind:'idle',enabled:true}));
 ipcMain.handle('gloom:get-auto-update-preferences',()=>({autoDownloadAndInstallUpdates:false}));
 ipcMain.handle('gloom:get-desktop-session-activity',()=>({runningAgentSessionCount:0}));
 const page=code=>window.webContents.executeJavaScript(code);
 async function until(check){
  for(let i=0;i<120;i++){if(await page(check))return;await delay(40);}
  throw Error(JSON.stringify({check,states,errors,text:await page('document.body.innerText.slice(0,120)')}));
 }
 try{
  await owner.initialize({get:async()=>({})});
  await window.loadURL(origin+'/');
  await until('window.gloom && document.getElementById("app").dataset.ready');
  await owner.check();
  await until('document.querySelector("#app button")?.getAttribute("aria-label")?.includes("0.2.19")');
  await page('document.querySelector("#app button").click()');
  const action=label=>'[...document.querySelectorAll("[role=dialog] button")].find(el=>el.textContent.trim()==='+JSON.stringify(label)+'&&!el.disabled)';
  await until('Boolean('+action('下载更新')+')');
  await page(action('下载更新')+'.click()');
  await until('Boolean('+action('取消下载')+')');
  await page(action('取消下载')+'.click()');
  await until('Boolean('+action('下载更新')+')');
  await page(action('下载更新')+'.click()');
  await until('Boolean('+action('显示安装包')+')');
  assert.deepEqual(revealed,[]);
  await page(action('显示安装包')+'.click()');
  await until('document.querySelector("[role=dialog]")===null');
  assert.equal(revealed.length,1);
  assert.deepEqual(await readFile(revealed[0]),bytes);
  assert.equal(states.at(-1),'idle');
  console.log('Native update flow passed',states.join(' → '));
 }finally{owner.stop();window.destroy();}
}
if(process.versions.electron){
 shell().then(()=>require('electron').app.exit(0),error=>{console.error(error);require('electron').app.exit(1);});
}else run().catch(error=>{console.error(error);process.exitCode=1;});
