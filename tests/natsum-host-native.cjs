// Run with the bundled Node: node natsum-host-native.cjs <extracted core> <bundled git> [temporary parent]
// 不依赖外部模型或已有配置。只在独立目录创建本轮项目、Git 仓库、原生终端和合成会话。
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {spawn,execFileSync}=require('node:child_process');
const {createInterface}=require('node:readline');
const {once}=require('node:events');
const {pathToFileURL}=require('node:url');
const {join,resolve,dirname,delimiter,toNamespacedPath}=require('node:path');
const {createHash}=require('node:crypto');
const {tmpdir}=require('node:os');
const {mkdtemp,mkdir,rm,readFile,writeFile,symlink,lstat,realpath}=require('node:fs/promises');
const {setTimeout:delay}=require('node:timers/promises');

test('原版 Host 项目切换、终端命令与本地会话持久化使用随包运行时',{
 skip:!process.argv[2]||!process.argv[3],timeout:80000,
},async t=>{
 const root=resolve(process.argv[2]),git=resolve(process.argv[3]);
 // A Windows %TEMP% value can use the short 8.3 alias. The host resolves
 // the actual path before constructing Explorer arguments and workspace IDs.
 const dir=await realpath(await mkdtemp(join(resolve(process.argv[4]??tmpdir()),'natsum-原生 验收-')));
 const workers=new Set();
 const begin=Date.now();
 const mark=label=>{if(process.platform==='win32')t.diagnostic('Host +'+(Date.now()-begin)+'ms '+label);};
 t.after(async()=>{
  for(const child of workers)if(child.exitCode===null)child.kill();
  await rm(dir,{recursive:true,force:true,maxRetries:5});
 });
 const profile=join(dir,'用户 甲','features'),project=join(dir,'启动 项目'),other=join(dir,'项目 乙');
 const source=join(root,'backend/natsum-core/src');
 const windows=process.platform==='win32';
 const env={HOME:profile,NATSUM_AUX_ROOT:profile,GLOOM_DATA_BASE_DIR:profile,NATSUM_SYSTEM_HOME:profile,
  NATSUM_GIT:git,GLOOM_GIT_BINARY:git,NATSUM_NODE:process.execPath,
  LANG:'en_US.UTF-8',TMPDIR:dir,TMP:dir,TEMP:dir,GIT_CONFIG_GLOBAL:join(profile,'.gitconfig'),
  PATH:[dirname(process.execPath),dirname(git),...(windows?[join(dirname(git),'../usr/bin'),
   join(process.env.SystemRoot,'System32')]:['/usr/bin','/bin'])].join(delimiter)};
 if(windows){
  for(const key of ['COMSPEC','PATHEXT','SYSTEMDRIVE','SYSTEMROOT','WINDIR','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','PROGRAMFILES','PROGRAMDATA'])
   if(process.env[key])env[key]=process.env[key];
  Object.assign(env,{USERPROFILE:profile,LOCALAPPDATA:join(profile,'AppData/Local'),APPDATA:join(profile,'AppData/Roaming')});
 }
 for(const path of [profile,project,other,env.APPDATA,env.LOCALAPPDATA].filter(Boolean))await mkdir(path,{recursive:true});
 const {bundledGitEnvironment}=await import(pathToFileURL(join(root,'backend/natsum-electron/host-platform.mjs')));
 Object.assign(env,bundledGitEnvironment(dirname(dirname(git))));
 assert.equal(env.NATSUM_GIT,git);
 const runGit=(...args)=>execFileSync(git,args,{env,windowsHide:true,encoding:'utf8'}).trim();
 assert.equal(resolve(runGit('--exec-path')),env.GIT_EXEC_PATH);
 runGit('-C',other,'init','-q');
 assert.match(await readFile(join(other,'.git/hooks/pre-commit.sample'),'utf8'),/^#!/);
 runGit('-C',other,'-c','user.name=Natsum','-c','user.email=local@invalid.example','commit','--allow-empty','-qm','init');
 runGit('clone','--quiet','--local',other,join(dir,'本地 克隆'));
 assert.equal(runGit('-C',join(dir,'本地 克隆'),'log','-1','--format=%s'),'init');
 await writeFile(join(other,'验收 文档.txt'),'内容');
 const python=join(dirname(process.execPath),windows?'../python/python.exe':'../python/bin/python3.13');
 const {openDesktopTarget}=await import(pathToFileURL(join(source,'native-desktop.mjs')));
 const {resolveOwnedPath}=await import(pathToFileURL(join(source,'native-paths.mjs')));
 if(windows){
  const opened=[];
  const launch=async(command,args)=>{
   assert.equal(command,python);
   const code=args.indexOf('-c')+1;
   // Use the embedded Windows interpreter and inspect the ShellExecute
   // arguments without opening an actual Explorer or browser window.
   args[code]='import os,json\nos.startfile=lambda *a,**kw: print(json.dumps([a,kw]))\n'+args[code];
   opened.push(JSON.parse(execFileSync(command,args,{env,windowsHide:true,encoding:'utf8'})));
  };
  const options={launch,env:{NATSUM_PYTHON:python},ownedPath:path=>resolveOwnedPath(path,[other])};
  const file=join(other,'验收 文档.txt');
  await openDesktopTarget('openInFileManager',file,options);
  await openDesktopTarget('openExternalFile',file,options);
  await openDesktopTarget('openInFileManager',other,options);
  await openDesktopTarget('openExternal','https://example.invalid/?a=1&b=2',options);
  assert.equal(opened[0][1].arguments,'/select,"'+file+'"');
  assert.deepEqual(opened[1][0],[file]);
  assert.deepEqual(opened[2][0],[other,'explore']);
  assert.deepEqual(opened[3][0],['https://example.invalid/?a=1&b=2']);
 }
 function start(file,arg){
  // Diagnose post-EOF handles without pinning the child or changing exit behavior.
  const inspect=windows?['--import','data:text/javascript,'+encodeURIComponent(
   "process.stdin.once('end',()=>{for(const ms of [2000,10000])setTimeout(()=>console.error('After EOF',ms,JSON.stringify(process.getActiveResourcesInfo())),ms).unref();});"
  )]:[];
  const child=spawn(process.execPath,[...inspect,join(source,file),arg],{env,cwd:root,windowsHide:true,stdio:['pipe','pipe','pipe']});
  let errors='',counter=0;
  const calls=new Map();
  const exit=once(child,'exit');
  child.stderr.setEncoding('utf8').on('data',chunk=>{errors=(errors+chunk).slice(-1536);});
  const lines=createInterface({input:child.stdout,crlfDelay:Infinity});
  lines.on('line',line=>{
   const result=JSON.parse(line),callback=calls.get(result.id);
   if(callback){calls.delete(result.id);callback(result);}
  });
  lines.on('close',()=>{for(const cb of calls.values())cb({ok:false,error:{message:errors||'Unexpected EOF'}});});
  workers.add(child);
  const send=async body=>{
   const id=String(++counter);
   const reply=new Promise(done=>calls.set(id,done));
   child.stdin.write(JSON.stringify({id,...body})+'\n');
   // The first describe also imports Gloom and its native modules. A fresh
   // Intel installation can spend more than 15s on that one-time check.
   const startup=counter===1&&file==='services-jsonl.mjs'&&body.method==='describe';
   const started=Date.now();
   const result=await Promise.race([reply,delay(startup?45000:15000,{ok:false,error:{message:'Service reply timeout'}},{ref:false})]);
   if(startup)t.diagnostic('Cold Host describe '+(Date.now()-started)+'ms');
   mark([body.service,body.method||body.op,result.ok?'ok':'rejected'].filter(Boolean).join('.'));
   assert.equal(result.ok,true,file+' '+body.method+' '+JSON.stringify(result.error));
   return result.value;
  };
  return {send,call:(service,method,...args)=>send({service,method,args}),
   close:async()=>{
    mark(file+' closing');
    child.stdin.end();
    const result=await Promise.race([exit,delay(20000,null,{ref:false})]);
    assert.ok(result,file+' did not terminate after EOF. '+errors);
    const [code]=result;
    assert.equal(code,0,errors);
    mark(file+' closed');
   }};
 }
 const host=start('services-jsonl.mjs',project);
 const catalog=await host.call('runtime','describe');
 assert.ok(catalog.terminal.includes('create')&&catalog.project.includes('saveProject'));
 const item=await host.call('project','saveProject',{name:'摄影工作区',roots:[other],primaryRoot:other,hostId:'local'});
 const opened=await host.call('project','prepareSession',{projectId:item.id,hostId:'local'});
 assert.equal(opened.workspacePath,other);
 assert.equal((await host.call('git','getWorkspaceRepositoryInfo',{workspacePath:other})).isGitAvailable,true);
 const entries=await host.call('file','readdir',{path:other});
 assert.ok(entries.some(row=>row.name==='验收 文档.txt'));
 const link=join(other,'外部目录');
 await symlink(join(dir,'本地 克隆'),link,windows?'junction':'dir');
 await assert.rejects(host.call('file','readdir',{path:link}),/outside the active workspace/);
 await assert.rejects(resolveOwnedPath(join(link,'新增.txt'),[other]),/outside the active workspace/);
 const openTerminal=()=>host.call('terminal','create',{cols:94,rows:26,cwd:other});
 const terminal=await openTerminal();
 if(windows){
  const sibling=await openTerminal();
  assert.notEqual(sibling.id,terminal.id);
  await host.call('terminal','write',{id:sibling.id,data:'echo hold > second-proof.txt\r'});
  for(let i=0;i<160;i++){
   if((await lstat(join(other,'second-proof.txt')).catch(()=>null))?.size)break;
   await delay(75);
  }
  assert.ok((await lstat(join(other,'second-proof.txt'))).size);
  await host.call('terminal','dispose',{id:sibling.id});
  const remaining=await host.call('terminal','listTerminalIdsUnderPath',{path:other});
  assert.deepEqual(remaining,[terminal.id]);
 }
 assert.ok(terminal.id);
 await host.call('terminal','resize',{id:terminal.id,cols:100,rows:30});
 await host.call('terminal','write',{id:terminal.id,data:'git --version > git-proof.txt\rnode --version > node-proof.txt\rexit\r'});
 for(const [file,pattern]of [['git-proof.txt',/git version [0-9]/],['node-proof.txt',/v[0-9]+\./]]){
  let output='';
  for(let i=0;i<160;i++){
   const bytes=await readFile(join(other,file)).catch(()=>Buffer.alloc(0));
   output=bytes.toString(bytes[0]===0xff&&bytes[1]===0xfe?'utf16le':'utf8').replace(/^\uFEFF/,'');
   if(pattern.test(output))break;
   await delay(75);
  }
  assert.equal(output.trim(),file==='git-proof.txt'?runGit('--version'):process.version,file+' emitted by '+terminal.shell);
 }
 if(windows){
  // Closing a tab and typing exit have different native disposal paths.
  let ids;
  for(let i=0;i<20;i++){
   ids=await host.call('terminal','listTerminalIdsUnderPath',{path:other});
   if(!ids.length)break;
   await delay(250);
  }
  assert.deepEqual(ids,[],'shell exit must release the project');
 }
 await host.call('project','deleteProject',item.id,'local');
 const projects=await host.call('project','readTree',{});
 assert.ok(!projects.projects.some(p=>p.id===item.id));
 await host.call('project','restoreProject',item.id,'local');
 assert.ok((await host.call('project','readTree',{})).projects.some(p=>p.id===item.id));
 assert.equal(await readFile(join(other,'验收 文档.txt'),'utf8'),'内容');
 await host.close();

 const db=join(profile,'会话 数据.sqlite');
 const first=start('history-jsonl.mjs',db);
 const scope={workspace:other,sessionId:'natsum-host-probe'};
 await first.send({op:'preferences',workspace:other,patch:{'gloom.autoDownloadAndInstallUpdates':true},expectedRevision:0});
 await first.send({op:'append',...scope,expectedTurnCount:0,turn:{id:'fixture',text:'测试',answer:'输出',reasoning:'',model:'fixture',started:1,ended:2,state:'completedSuccess'}});
 await first.close();
 const second=start('history-jsonl.mjs',db);
 const loaded=await second.send({op:'load',...scope});
 assert.equal((await second.send({op:'preferences',workspace:other})).values['gloom.autoDownloadAndInstallUpdates'],true);
 assert.equal(loaded.turns[0].answer,'输出');
 assert.equal((await second.send({op:'list',workspace:project})).sessions.length,0);
 const row=(await second.send({op:'list',workspace:other})).sessions.find(s=>s.id===scope.sessionId);
 const dataRoot=join(dir,'数据'),hash=createHash('sha256').update(other).digest('hex').slice(0,24);
 const profileDir=join(dataRoot,'native-sessions',hash,scope.sessionId);
 const path=join('zcode','native-state','local','storage','cli','plugins');
 const shared=join(dataRoot,'kernel-homes','zcode','plugins'),junction=join(profileDir,path);
 await mkdir(shared,{recursive:true});
 await mkdir(dirname(junction),{recursive:true});
 await writeFile(join(shared,'保留'),'共享组件');
 await symlink(shared,junction,windows?'junction':'dir');
 const identity=await lstat(junction,{bigint:true});
 const owned={path,target:toNamespacedPath(shared),device:String(identity.dev),inode:String(identity.ino),mtimeNs:String(identity.mtimeNs)};
 const purge={op:'purgeOwned',...scope,dataRoot,expectedTurnCount:row.turnCount,expectedUpdatedAt:row.updatedAt};
 await assert.rejects(second.send({...purge,ownedLinks:[{...owned,inode:'-1'}]}),/storage_symlink/);
 await second.send({...purge,ownedLinks:[owned]});
 await assert.rejects(lstat(profileDir),{code:'ENOENT'});
 assert.equal(await readFile(join(shared,'保留'),'utf8'),'共享组件');
 await second.close();
});
