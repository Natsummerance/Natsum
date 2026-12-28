// 隔离验收。只使用手工目录、本机临时目录与模拟的 BrowserWindow，不启动桌面、LaunchAgent 或公网下载。
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {EventEmitter} from 'node:events';
import {mkdtemp,readFile,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import {artifactSuffix,checkRelease,compareVersion,githubRelease,mirrorRelease} from '../backend/natsum-electron/update-feed.mjs';
import {downloadRelease,verifiedInstaller} from '../backend/natsum-electron/update-download.mjs';
import {createNatsumUpdates} from '../backend/natsum-electron/update-controller.mjs';

const blob=Buffer.from('Natsum fixture'), digest=createHash('sha256').update(blob).digest('hex');
const repo='https://github.com/Natsummerance/Natsum';
const scenarios=[
 ['darwin','arm64',false,'macOS-arm64.dmg'], ['darwin','x64',false,'macOS-x64.dmg'],
 ['win32','x64',false,'Windows-x64-Setup.exe'], ['linux','x64',false,'linux-amd64.deb'],
 ['linux','x64',true,'linux-amd64.tar.gz'],
];
function mirror(version='0.2.19'){
 return {repository_url:repo,releases_url:repo+'/releases',version,assets:scenarios.map(([,,,suffix])=>{
  const name='Natsum-'+version+'-'+suffix;
  return {version,name,bytes:blob.length,sha256:digest,mirror_url:'/downloads/natsum/'+name,github_url:repo+'/releases/download/v'+version+'/'+name};
 })};
}
function github(version='0.2.19'){
 return {tag_name:'v'+version,html_url:repo+'/releases/tag/v'+version,draft:false,prerelease:false,
  assets:mirror(version).assets.map(row=>({name:row.name,size:row.bytes,browser_download_url:row.github_url,state:'uploaded',digest:'sha256:'+digest}))};
}
const arm=scenarios[0][3];
const update=mirrorRelease(mirror(),arm);
function fetcher(mirrorData,githubData){
 return async (url,options)=>{
  assert.equal(options.credentials,'omit');assert.equal(options.redirect,'error');
  assert.equal(new Headers(options.headers).has('Authorization'),false);
  const data=new URL(url).hostname==='ai.iphone5.cn'?mirrorData:githubData;
  return typeof data==='number'?new Response('error',{status:data}):Response.json(data);
 };
}
test('版本和安装类型精确匹配，平台最高版本不替代同平台的另一种安装包',()=>{
 assert.ok(compareVersion('0.10.1','0.9.100')>0);
 for(const v of ['0.1.1-preview','0.01.2','2.9.1/../x','1.8','1.2.3\n',null,1])assert.throws(()=>compareVersion('0.1.2',v));
 for(const [platform,arch,portable,suffix]of scenarios){
  assert.equal(artifactSuffix(platform,arch,portable),suffix);
  const catalog=mirror();catalog.version='0.2.25';
  const row=mirrorRelease(catalog,suffix);
  assert.equal(row.version,'0.2.19');assert.equal(row.name,'Natsum-0.2.19-'+suffix);
  assert.equal(githubRelease(github(),suffix).name,row.name);
 }
 for(const pair of [['linux','arm64'],['win32','ia32'],['darwin','ia32']])assert.throws(()=>artifactSuffix(...pair));
});
test('目录身份、状态、唯一性与字节数检查防止重定向和意外降级',()=>{
 for(const alter of [r=>r.repository_url+='x',r=>r.assets.push(r.assets[0]),r=>r.assets[0].github_url+='?other',
  r=>r.assets[0].mirror_url='//other.invalid',r=>r.assets[0].sha256='a',r=>r.assets[0].bytes=0,
  r=>r.assets[0].bytes=2**40,r=>r.assets.shift()]){
  const row=mirror();alter(row);assert.throws(()=>mirrorRelease(row,arm));
 }
 for(const alter of [r=>r.tag_name='v0.2.19-rc1',r=>r.draft=true,r=>r.prerelease=true,r=>r.html_url+='/fake',
  r=>r.assets.push(r.assets[0]),r=>r.assets[0].state='started',r=>r.assets[0].browser_download_url+='?bad',
  r=>r.assets[0].digest='sha256:x',r=>r.assets[0].size='900']){
  const row=github();alter(row);assert.throws(()=>githubRelease(row,arm));
 }
});
test('GitHub 匿名 403 走国内镜像，站点异常可回 GitHub，冲突和离线不会谎报最新',async()=>{
 const check=(one,two,version='0.2.18')=>checkRelease({current:version,suffix:arm,fetch:fetcher(one,two)});
 assert.deepEqual(await check(mirror(),403),update);
 assert.equal((await check(502,github())).name,update.name);
 assert.equal((await check(mirror(),github('0.2.20'))).version,'0.2.20');
 assert.equal((await check(mirror('0.2.20'),github())).version,'0.2.20');
 assert.equal(await check(mirror(),403,'0.2.19'),null);
 assert.equal(await check(mirror(),github(),'0.3.0'),null);
 const bad=github();bad.assets[0].digest='sha256:'+'b'.repeat(64);
 await assert.rejects(check(mirror(),bad));
 await assert.rejects(check(500,403));
});

class DownloadSession extends EventEmitter{
 constructor({data=blob,interrupt=false,location}={}){
  super();this.data=data;this.interrupt=interrupt;this.location=location;
  this.webRequest={onBeforeRequest:hook=>{this.beforeRequest=hook;}};
 }
 downloadURL(url){
  const item=new EventEmitter();
  const chain=this.location?[url,this.location]:[url];
  let saved,blocked=false;
  item.getURLChain=()=>chain;
  item.getTotalBytes=()=>this.data.length;
  item.getReceivedBytes=()=>this.data.length;
  item.setSavePath=value=>saved=value;
  item.cancel=()=>{blocked=true;item.emit('done',{},'cancelled');};
  queueMicrotask(async()=>{
   this.emit('will-download',{preventDefault(){blocked=true;}},item);
   if(blocked||!saved)return;
   await writeFile(saved,this.data);
   item.emit('updated',{},'progressing');
   if(!blocked)item.emit('done',{},this.interrupt?'interrupted':'completed');
  });
 }
}
async function temporary(t){
 const root=await mkdtemp(join(tmpdir(),'natsum-update-test-'));
 t.after(()=>rm(root,{force:true,recursive:true}));
 return root;
}
test('隔离下载、大小与 SHA 校验、重用和展示前复核',async t=>{
 const root=await temporary(t),events=[];
 const controller=new AbortController();
 const path=await downloadRelease({root,release:update,createSession:()=>new DownloadSession(),
  signal:controller.signal,progress:n=>events.push(n)});
 assert.equal(path,await verifiedInstaller(root,update));
 assert.deepEqual(await readFile(path),blob);
 assert.ok(events.includes(blob.length));
 await writeFile(path,Buffer.alloc(blob.length));
 assert.equal(await verifiedInstaller(root,update),null);
 await assert.rejects(downloadRelease({root,release:update,createSession:()=>new DownloadSession({data:Buffer.alloc(blob.length)}),
  signal:controller.signal,progress:()=>{}}));
 assert.equal(await verifiedInstaller(root,update),null);
});
test('外域跳转、中断、截断或取消时不产生可用安装包',async t=>{
 for(const options of [{location:'https://bad.invalid/fixture'},{interrupt:true},{data:Buffer.from('short')},{cancel:true}]){
  const root=await temporary(t),controller=new AbortController();
  await assert.rejects(downloadRelease({root,release:update,createSession:()=>new DownloadSession(options),
   signal:controller.signal,progress:()=>{if(options.cancel)controller.abort();}}));
  assert.equal(await verifiedInstaller(root,update),null);
 }
});

const channels=Object.fromEntries(['DownloadUpdate','CancelUpdateDownload','SkipUpdateVersion','QuitAndInstallUpdate','UpdateCheckResult'].map(k=>[k,k]));
async function desktop(t,options={}){
 const root=await temporary(t),app=Object.assign(new EventEmitter(),{isPackaged:true});
 const powerMonitor=new EventEmitter(),ipc=new Map(),states=[],results=[],opened=[];
 const frame={url:'http://127.0.0.1:3200/assets/electron/natsum.html'};
 const webContents={mainFrame:frame,getURL:()=>frame.url,send:(channel,body)=>results.push([channel,body])};
 const win={webContents,isDestroyed:()=>false};
 const preferences={};
 let calls=0,now=1000;
 const controller=createNatsumUpdates({channels,app,powerMonitor,publish:row=>states.push(row),isTrusted:url=>url===frame.url,
  BrowserWindow:{getFocusedWindow:()=>win},ipcMain:{handle:(name,fn)=>ipc.set(name,fn)},
  shell:{showItemInFolder:p=>opened.push(p)},clock:()=>now,
  current:'0.2.18',root,platform:'darwin',arch:'arm64',enabled:true,
  check:async()=>{calls++;return update;},session:{fromPartition:()=>new DownloadSession()},...options});
 await controller.initialize({get:async()=>preferences,update:async row=>{Object.assign(preferences,row);}});
 const invoke=(name,...args)=>ipc.get(name)({senderFrame:frame,sender:webContents},...args);
 t.after(()=>controller.stop());
 return {root,controller,preferences,invoke,ipc,states,win,results,opened,powerMonitor,app,calls:()=>calls,advance:m=>now+=m};
}
test('启动、聚焦、唤醒共用同一轮。点击检查只返回一次，不被每次聚焦放大',async t=>{
 const host=await desktop(t);
 await Promise.all([host.controller.check(),host.controller.manual(host.win),host.controller.manual(host.win)]);
 assert.equal(host.calls(),1);assert.equal(host.results.length,1);
 assert.equal(host.states.at(-1).kind,'update-available');
 host.powerMonitor.emit('resume');host.app.emit('browser-window-focus');
 assert.equal(host.calls(),1);assert.equal(host.opened.length,0);
 host.advance(6*3600*1000);
 await host.controller.check();assert.equal(host.calls(),2);
 host.controller.stop();host.advance(6*3600*1000);host.powerMonitor.emit('resume');await host.controller.check();
 assert.equal(host.calls(),2);
});
test('非正式桌面及外部 frame 不允许驱动更新',async t=>{
 const host=await desktop(t,{enabled:false});
 await host.controller.check();assert.equal(host.calls(),0);assert.equal(host.states.at(-1).enabled,false);
 const normal=await desktop(t);
 await assert.rejects(normal.ipc.get('DownloadUpdate')({senderFrame:{url:'https://example.invalid/'},sender:normal.win.webContents}));
 assert.equal(normal.opened.length,0);assert.equal(normal.calls(),0);
});
test('跳过只影响单一稳定版本，手动点击可恢复；下载和系统交接需独立操作',async t=>{
 const host=await desktop(t);
 await host.controller.check();
 await assert.rejects(host.invoke('SkipUpdateVersion','100.0.0'));
 await host.invoke('SkipUpdateVersion',update.version);
 assert.equal(host.preferences.skippedElectronUpdateVersions.stable,update.version);
 host.advance(6*3600*1000);await host.controller.check();
 assert.equal(host.states.at(-1).kind,'idle');
 await host.controller.manual(host.win);
 assert.equal(host.states.at(-1).kind,'update-available');
 await host.invoke('DownloadUpdate');
 assert.equal(host.states.at(-1).kind,'update-downloaded');
 assert.equal(host.opened.length,0);
 await host.invoke('QuitAndInstallUpdate');
 assert.equal(host.opened.length,1);
 assert.deepEqual(await readFile(host.opened[0]),blob);
 assert.equal(host.states.at(-1).kind,'idle');
});
test('已下载的包发生变化时拒绝展示；自动检查失败时仍可重试已发现的版本',async t=>{
 let offline=false;
 const host=await desktop(t,{check:async()=>{if(offline)throw Error('private detail');return update;}});
 await host.controller.check();
 offline=true;await host.controller.manual(host.win);
 assert.equal(host.states.at(-1).kind,'update-available');
 assert.equal(host.results.at(-1)[1].kind,'error');assert.ok(!JSON.stringify(host.results).includes('private detail'));
 await host.invoke('DownloadUpdate');
 await writeFile(await verifiedInstaller(host.root,update),Buffer.alloc(blob.length));
 await assert.rejects(host.invoke('QuitAndInstallUpdate'));
 assert.equal(host.opened.length,0);
 assert.equal(host.states.at(-1).kind,'update-available');
});
test('自动下载开关可用且完成不主动打开安装器',async t=>{
 const host=await desktop(t);
 host.preferences.autoDownloadAndInstallUpdates=true;
 await host.controller.check();
 assert.equal(host.states.at(-1).kind,'update-downloaded');assert.equal(host.opened.length,0);
 assert.deepEqual(host.results,[]);
});

test('Windows 更新在退出后交接，不打断当前任务，也不重复安装',async t=>{
 const target=mirrorRelease(mirror('0.2.20'),scenarios[2][3]);
 const {handoff}=await import('../backend/natsum-electron/install-update.mjs');
 for(const type of ['idle','busy','auto','never','corrupt']){
  const starts=[];
  const installer={idle:async()=>type!=='busy'};
  const dispatch=options=>handoff({...options,pid:2153,launch(command,args,options){
   const proc=Object.assign(new EventEmitter(),{unref(){}});
   starts.push({command,args,options});
   queueMicrotask(()=>proc.emit('spawn'));
   return proc;
  }});
  const host=await desktop(t,{platform:'win32',arch:'x64',installer,dispatch,check:async()=>target});
  let quitCount=0;
  host.app.quit=()=>quitCount++;
  host.preferences.autoDownloadAndInstallUpdates=type==='auto';
  await host.controller.check();
  if(type!=='auto')await host.invoke('DownloadUpdate');
  assert.equal(host.states.at(-1).kind,'update-downloaded');
  await host.controller.manual(host.win);
  assert.equal(host.results.at(-1)[1].kind,'ready');
  if(type==='never'){assert.equal(await installer.plan(),undefined);continue}
  if(type!=='auto')await host.invoke('QuitAndInstallUpdate');
  await new Promise(resolve=>setImmediate(resolve));
  const reopen=['idle','corrupt'].includes(type);
  assert.equal(quitCount,Number(reopen));
  assert.equal(starts.length,0);
  const apply=await installer.plan();
  const verified=await verifiedInstaller(host.root,target);
  assert.ok(verified);
  if(type==='corrupt'){
   await writeFile(verified,Buffer.alloc(blob.length));
   await assert.rejects(apply(),/changed/);
   assert.equal(starts.length,0);
   continue;
  }
  await apply();
  assert.equal(starts.length,1);
  assert.equal(starts[0].command,verified);
  assert.deepEqual(starts[0].args,['/S','/NATSUM_UPDATE_PID=2153',...(reopen?['/NATSUM_REOPEN=1']:[])]);
  assert.equal(starts[0].options.cwd,host.root);
  assert.equal(starts[0].options.detached,true);
 }
});
