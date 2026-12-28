// The application directory contains only this entry and package.json. All
// business code comes from desktop.py's verified immutable core/kernel install.
import {app,dialog} from 'electron';
import {spawn} from 'node:child_process';
import {constants} from 'node:fs';
import {open,readFile,realpath,stat,lstat,appendFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {homedir} from 'node:os';
import {join,resolve,isAbsolute,delimiter} from 'node:path';
import {pathToFileURL} from 'node:url';

const resources=process.resourcesPath;
const windows=process.platform==='win32';
let data=process.platform==='darwin'?join(homedir(),'Library/Application Support/Natsum'):
 windows?join(process.env.LOCALAPPDATA||join(homedir(),'AppData/Local'),'Natsum'):
 join(process.env.XDG_DATA_HOME||join(homedir(),'.local/share'),'Natsum');
const python=join(resources,windows?'python/python.exe':'python/bin/python3.13');
const node=join(resources,windows?'bin/node.exe':'bin/node');
let owner,releasePromise;
const updates={};
async function prepareUpdate(){
 if(!updates.plan||!owner?.owned||process.argv.includes('--check-window'))return;
 if(windows&&await lstat(join(process.env.LOCALAPPDATA,'Natsum.Desktop/pending.json'))
    .then(()=>true,e=>{if(e.code==='ENOENT')return false;throw e}))return;
 return updates.plan();
}
const release=()=>releasePromise??=owner?.owned?owner.release():Promise.resolve({stopped:false});
const originalExit=app.exit.bind(app);
// The original Main normally finishes its shutdown barrier with app.exit(),
// which skips will-quit. Preserve that barrier and add only this owned backend
// release; the original Source owner still decides whether stopping is safe.
let exiting=false;
app.exit=(code=0)=>{
 if(exiting)return;
 exiting=true;
 void (async()=>{
  const apply=code===0?await prepareUpdate().catch(()=>null):null;
  const result=await release();
  if(apply&&result?.stopped===true&&!result.busy)await apply();
 })().catch(()=>console.error('Natsum: update postponed')).finally(()=>originalExit(code));
};
app.on('will-quit',event=>{event.preventDefault();app.exit(0);});

async function privateJson(file,{secret=false}={}){
 let handle;
 try{
  if(windows&&(await lstat(file)).isSymbolicLink())throw Error('Natsum 启动记录不能是链接');
  handle=await open(file,constants.O_RDONLY|(constants.O_NOFOLLOW??0));
  const info=await handle.stat();
  if(!info.isFile()||info.size>65536||(typeof process.getuid==='function'&&info.uid!==process.getuid())||(secret&&!windows&&(info.mode&0o077)))throw Error('Natsum 本机启动元数据归属无效');
  return JSON.parse(await handle.readFile('utf8'));
 }finally{await handle?.close();}
}
async function desktopStart(){
 const child=spawn(python,['-I','-B','-X','utf8',join(resources,'desktop.py'),'--json','--electron-parent'],{
  cwd:resources,windowsHide:true,env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},stdio:['ignore','pipe','pipe']});
 let stdout='',stderr='',invalid=false;
 for(const [stream,key]of [[child.stdout,'stdout'],[child.stderr,'stderr']])stream.on('data',chunk=>{
  if(key==='stdout'){stdout+=chunk;invalid||=Buffer.byteLength(stdout)>65536;}
  else {stderr+=chunk;if(Buffer.byteLength(stderr)>65536)stderr=stderr.slice(-32768);}
 });
 const code=await new Promise((resolve,reject)=>{child.once('error',reject);child.once('close',resolve);});
 if(code!==0||invalid){
  const log=join(data,'desktop.log');
  // Keep Python startup failures in the same log as the service, never
  // present an interpreter traceback in a Windows or macOS alert.
  if(stderr)await appendFile(log,'\n'+new Date().toISOString()+' desktop\n'+stderr,{mode:0o600}).catch(()=>{});
  throw Error('Natsum 本机服务启动失败，请查看 '+log);
 }
 const result=JSON.parse(stdout);
 const url=new URL(result.url);
 if(url.protocol!=='http:'||url.hostname!=='127.0.0.1'||!url.port||url.username||url.password||url.search||url.hash||url.pathname!=='/'||!Number.isSafeInteger(result.pid)||result.pid<1||typeof result.owner!=='boolean')throw Error('Natsum 桌面启动结果无效');
 return {...result,url:url.origin};
}
async function initialize(){
 const locations=windows?await import('./windows-storage.mjs'):null;
 if(locations&&await locations.beforeWindowsStart())return;
 const launched=await desktopStart();
 if(!process.argv.includes('--check-window')){
  updates.idle=async()=>{
   const response=await fetch(launched.url+'/natsum-files/v1/natsum/platform',{method:'POST',
    headers:{Origin:launched.url,'Content-Type':'application/json','X-Natsum-Intent':'1'},
    body:JSON.stringify({method:'getDesktopSessionActivity',args:[]}),signal:AbortSignal.timeout(7000)});
   return response.ok&&(await response.json()).value?.runningAgentSessionCount===0;
  };
  app[Symbol.for('natsum.desktop.safeUpdate')]=updates;
 }
 if(windows&&launched.runtime){
  if(![launched.runtime,launched.personal,launched.plugins].every(p=>typeof p==='string'&&isAbsolute(p)))throw Error('目录无效');
  data=launched.runtime;
  process.env.NATSUM_DATA_ROOT=launched.personal;
  process.env.NATSUM_PLUGIN_ROOT=launched.plugins;
  locations.bindWindowsStorage(launched.url);
 }
 const digest=(await readFile(join(resources,'core.sha256'),'utf8')).trim().split(/\s+/)[0];
 const kernelDigest=(await readFile(join(resources,'kernels.sha256'),'utf8')).trim();
 if(!/^[a-f0-9]{64}$/i.test(digest)||!/^[a-f0-9]{64}$/i.test(kernelDigest))throw Error('Natsum 安装版本摘要无效');
 const version=createHash('sha256').update(digest+kernelDigest).digest('hex');
 // Keep Windows native helpers below MAX_PATH while matching both archives
 // by their full packaged identity, including on an already prepared install.
 const folder=windows?version.slice(0,16):version;
 const codeRoot=join(data,'versions',folder);
 // A fresh install has no language toolchain on PATH. Both the Main/Host
 // children and the service must resolve the exact same private executables.
 const git=join(codeRoot,'runtime/deps/git');
 const bins=[join(resources,'bin'),join(resources,windows?'python':'python/bin'),
  join(codeRoot,'runtime/deps/file-tools'),join(git,windows?'cmd':'bin'),...(windows?[join(git,'usr/bin')]:[])];
 process.env.PATH=[...bins,process.env.PATH].filter(Boolean).join(delimiter);
 process.env.NATSUM_NODE=node;
 process.env.NATSUM_PYTHON=python;
 const record=await privateJson(join(data,'process.json'));
 if(record.pid!==launched.pid||record.url!==launched.url||record.version!==version||typeof record.workspace!=='string'||!isAbsolute(record.workspace))throw Error('Natsum 安装实例与当前版本不一致');
 if(!(await stat(codeRoot)).isDirectory()||await realpath(codeRoot)!==join(await realpath(join(data,'versions')),folder))throw Error('Natsum 当前版本目录无效');
 if(windows&&(await privateJson(join(codeRoot,'.natsum-runtime.json'))).version!==version)throw Error('Natsum 安装版本不匹配');
 const info=await fetch(launched.url+'/natsum-files/v1/workspace/info',{method:'POST',headers:{Origin:launched.url,'Content-Type':'application/json'},body:'{}',signal:AbortSignal.timeout(5000)});
 if(!info.ok||(await info.json()).value?.root!==record.workspace)throw Error('Natsum 本机工作区与启动记录不一致');
 const ready=await fetch(launched.url+'/natsum-files/v1/natsum/gloom',{method:'POST',headers:{Origin:launched.url,'Content-Type':'application/json','X-Natsum-Intent':'1'},body:JSON.stringify({service:'runtime',method:'describe',args:[]}),signal:AbortSignal.timeout(20000)});
 if(!ready.ok)throw Error('Natsum 原生服务目录尚未就绪');
 await ready.body?.cancel();
 const receiptFile=join(windows&&launched.personal||join(homedir(),'.natsum'),'features/source-owner.json');
 const receipt=await privateJson(receiptFile,{secret:true});
 if(receipt.version!==1||receipt.ownerPid!==launched.pid||receipt.origin!==launched.url||receipt.workspace!==record.workspace)throw Error('Natsum 私有服务凭据与当前实例不一致');
 const runtimePath=join(codeRoot,'backend/natsum-source-server/owner-runtime.mjs');
 const bootstrapPath=join(codeRoot,'backend/natsum-electron/bootstrap.mjs');
 for(const file of [runtimePath,bootstrapPath])if(await realpath(file)!==join(await realpath(codeRoot),file.slice(codeRoot.length+1)))throw Error('Natsum 产品入口不在当前安装版本内');
 const {connectNatsumSourceOwnerReceipt}=await import(pathToFileURL(runtimePath).href);
 owner=await connectNatsumSourceOwnerReceipt(receiptFile,{ownerPid:launched.pid,workspace:record.workspace,upstream:launched.url,owned:launched.owner});
 process.env.NATSUM_ELECTRON_OWNER_FILE=receiptFile;
 process.env.NATSUM_ELECTRON_DATA_ROOT=data;
 // Production must never inherit an engineering fixture or a second direct
 // owner context from a parent terminal/application.
 delete process.env.NATSUM_ELECTRON_OWNER_FIXTURE;
 delete process.env.NATSUM_ELECTRON_PRODUCT_PROBE;
 delete process.env.NATSUM_ELECTRON_OWNER_CONTEXT;
 await import(pathToFileURL(bootstrapPath).href);
}
try{await initialize();}
catch(error){
 console.error('Natsum desktop bootstrap failed:',error);
 await release();
 dialog.showErrorBox('Natsum 启动失败',String(error?.message??error));
 app.exit(1);
}
