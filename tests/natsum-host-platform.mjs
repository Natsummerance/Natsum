import test from 'node:test';
import {isWorkspaceRoot,workspaceChild,selectedWorkspace,workspaceHeaders,workspaceNavigationUrl} from '../frontend/gloom-app/packages/web/src/natsum-workspace.ts';
import assert from 'node:assert/strict';
import {join,dirname} from 'node:path';
import {mkdtemp,mkdir,realpath,readFile,rm,symlink,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {once} from 'node:events';
import {createServer,Socket} from 'node:net';
import {randomUUID} from 'node:crypto';
import {hostToolEnvironment,bundledGitEnvironment,natsumRevealPath} from '../backend/natsum-electron/host-platform.mjs';
import {sameLinkTarget,windowsFilePath,resolveOwnedPath} from '../backend/natsum-core/src/native-paths.mjs';
import {needsDesktopConfirmation,openDesktopTarget} from '../backend/natsum-core/src/native-desktop.mjs';
import {windowsRead} from '../backend/natsum-codex/requests.mjs';
import {spawnNativeTerminal} from '../backend/natsum-core/src/native-terminal.mjs';

test('Windows Codex may read project files through a plain system PowerShell command',()=>{
 const env={SystemRoot:'C:\\Windows',ProgramFiles:'C:\\Program Files'};
 const run=(cmd,path=env.ProgramFiles+'\\PowerShell\\7\\pwsh.exe',arg=cmd)=>
   windowsRead('"' + path + '" -Command \''+cmd+'\'',arg,env);
 assert(run('cat read-me.txt'));
 const escaped=(env.ProgramFiles+'\\PowerShell\\7\\pwsh.exe').replaceAll('\\','\\\\');
 assert(run('cat read-me.txt',escaped));
 assert(!run('cat read-me.txt',escaped.replace('Files','Files\\\\..\\\\Other')));
 assert(run('Get-Content 中文.txt',env.SystemRoot+'\\System32\\WindowsPowerShell\\v1.0\\powershell.exe'));
 assert(run('rg -n test src'));
 for(const cmd of ['cat read-me.txt;exit','cat $(echo hi)','cat a>b','rg --pre x data','cat ../other',
   'cat C:\\windows\\system.ini','cat \\\\server\\share','dir -r | write-host','cat file.txt:metadata'])
   assert.equal(run(cmd),false,cmd);
 assert(!run('cat read-me.txt','D:\\pwsh.exe'));
 assert(!run('cat read-me.txt',undefined,'cat other'));
});
async function temporary(t){
 const root=await realpath(await mkdtemp(join(tmpdir(),'natsum-平台 验收-')));
 t.after(()=>rm(root,{recursive:true,force:true}));
 return root;
}
test('only private Git helper names and shell essentials cross the native Host boundary',async t=>{
 const root=await temporary(t);
 assert.deepEqual(bundledGitEnvironment(root),{});
 for(const windows of [true,false]){
  const binary=join(root,windows?'cmd/git.exe':'bin/git');
  const prefix=windows?join(root,'ucrt64'):root;
  await mkdir(dirname(binary),{recursive:true});
  await writeFile(binary,'fixture');
  const git=bundledGitEnvironment(root,windows);
  assert.deepEqual(git,{NATSUM_GIT:binary,GLOOM_GIT_BINARY:binary,
   GIT_EXEC_PATH:join(prefix,'libexec/git-core'),GIT_TEMPLATE_DIR:join(prefix,'share/git-core/templates')});
  const expected={...git,Path:root,NATSUM_NODE:'node',NATSUM_PYTHON:'python',systemroot:'windows',ComSpec:'cmd',PATHEXT:'.EXE'};
  assert.deepEqual(hostToolEnvironment({...expected,GIT_CONFIG_COUNT:'2',GIT_DIR:root,GIT_WORK_TREE:root,NATSUM_LOCAL_CAPABILITY:'no',GLOOM_API_KEY:'no'}),expected);
 }
});

test('owned files resolve symlinks before matching; missing leaves and deleted registered roots still work',async t=>{
 const root=await temporary(t),workspace=join(root,'项目'),outside=join(root,'另一个项目');
 const missing=join(root,'已移除'),inside=join(workspace,'..cache'),link=join(workspace,'外部');
 await mkdir(inside,{recursive:true});await mkdir(outside);
 await symlink(outside,link,process.platform==='win32'?'junction':'dir');
 const roots=[missing,workspace];
 assert.equal(await resolveOwnedPath(missing,roots),missing);
 assert.equal(await resolveOwnedPath(join(inside,'新建.txt'),roots),join(inside,'新建.txt'));
 await assert.rejects(resolveOwnedPath(outside,roots),/outside/);
 await assert.rejects(resolveOwnedPath(link,roots),/outside/);
 await assert.rejects(resolveOwnedPath(join(link,'新建.txt'),roots),/outside/);
 assert.equal(await resolveOwnedPath(link,[...roots,outside]),outside);
 await rm(outside,{recursive:true,force:true});
 await assert.rejects(resolveOwnedPath(join(link,'新建.txt'),roots));
});

test('NT junction prefixes compare only equivalent absolute Windows files',()=>{
 const path='D:\\我的 项目\\插件';
 for(const alternate of ['d:/我的 项目/插件','\\\\?\\'+path,'\\??\\'+path])assert.equal(sameLinkTarget(alternate,path,'win32'),true);
 assert.equal(sameLinkTarget('\\\\?\\UNC\\server\\share\\文件','\\\\SERVER\\share\\文件','win32'),true);
 for(const bad of ['\\\\.\\pipe\\foo','\\\\?\\GLOBALROOT\\Device\\x','D:foo','D:\\nul.pdf','D:\\a:stream',path+'\\..\\插件',path+'.','/root']){
  assert.throws(()=>windowsFilePath(bad));
  assert.equal(sameLinkTarget(bad,path,'win32'),false);
 }
 assert.equal(sameLinkTarget('/my/FOLDER','/my/folder','darwin'),false);
});
test('desktop Reveal selects files without invoking the default application; Mac package directories address Finder',async t=>{
 const root=await temporary(t),file=join(root,'演示.cmd'),app=join(root,'应用.app');
 await writeFile(file,'fixture');await mkdir(app);
 const calls=[];
 const shell={openPath:async path=>{calls.push(['open',path]);return '';},showItemInFolder:path=>calls.push(['reveal',path])};
 const launch=async(command,args)=>calls.push([command,...args]);
 for(const platform of ['win32','darwin','linux'])assert.equal(await natsumRevealPath(shell,file,platform,launch),'');
 assert.equal(await natsumRevealPath(shell,root,'win32',launch),'');
 assert.equal(await natsumRevealPath(shell,app,'darwin',launch),'');
 assert.match(await natsumRevealPath(shell,join(root,'未创建'),'linux',launch),/ENOENT/);
 assert.deepEqual(calls,[['reveal',file],['reveal',file],['reveal',file],['open',root],['/usr/bin/open','-a','Finder','--',app]]);
});
test('web fallback honors Gloom executable confirmations and never invokes an interpolated shell',async()=>{
 const source=await readFile(new URL('../frontend/gloom-app/packages/desktop/src/main/file-open-apps/executableOpenGuard.ts',import.meta.url),'utf8');
 const calls=[];
 const options={env:{NATSUM_PYTHON:'C:\\embedded\\python.exe'},ownedPath:async x=>x,
  inspect:async()=>({isDirectory:()=>false,isFile:()=>true,mode:0o644}),
  launch:async(command,args,settings)=>{assert.equal(settings.shell,undefined);calls.push([command,args]);}};
 for(const platform of ['win32','darwin','linux']){
  const list=source.match(new RegExp(platform+': new Set\\(\\[([\\s\\S]*?)\\]\\)'))?.[1];
  assert.ok(list);
  for(const [,extension]of list.matchAll(/"([^"]+)"/g)){
   const path=(platform==='win32'?'C:\\':'/')+'我的文档.'+extension.toUpperCase();
   assert.equal(needsDesktopConfirmation(path,platform),true);
   await assert.rejects(openDesktopTarget('openExternalFile',path,{...options,platform}),/可执行文件/);
  }
  for(const url of ['file:///sample','javascript:alert(1)','https://user@example.invalid/'])
   await assert.rejects(openDesktopTarget('openExternal',url,{...options,platform}),/Unsupported/);
 }
 assert.equal(calls.length,0);
 const file='C:\\项目 & 样图\\文档.png';
 await openDesktopTarget('openInFileManager',file,{...options,platform:'win32'});
 await openDesktopTarget('openExternal','https://example.invalid/?a=1&b=2',{...options,platform:'win32'});
 assert.equal(calls[0][0],options.env.NATSUM_PYTHON);
 assert.deepEqual(calls[0][1].slice(-2),['reveal',file]);
 assert.deepEqual(calls[1][1].slice(-2),['open','https://example.invalid/?a=1&b=2']);
 assert.ok(!calls[0][1].at(-3).includes(file));
 await openDesktopTarget('openInFileManager','/项目/a.txt',{...options,platform:'darwin'});
 assert.deepEqual(calls.at(-1),['/usr/bin/open',['-R','--','/项目/a.txt']]);
 const launch=async(...args)=>{if(args[0]==='xdg-open')throw Object.assign(Error('not found'),{code:'ENOENT'});await options.launch(...args);};
 await openDesktopTarget('openInFileManager','/项目/a.txt',{...options,launch,platform:'linux'});
 assert.deepEqual(calls.at(-1),['gio',['open','/项目']]);
});
test('only the pre-launch ConPTY DLL failure retries the Windows system console',()=>{
 const options={useConptyDll:true,cwd:'C:\\测试'},seen=[];
 const pty={spawn(file,args,options){seen.push(options);if(options.useConptyDll)throw Error('Cannot launch conpty');return 'running';}};
 assert.equal(spawnNativeTerminal(pty,'cmd',[],options,'win32'),'running');
 assert.deepEqual(seen,[options,{...options,useConptyDll:false}]);
 let attempts=0;
 assert.throws(()=>spawnNativeTerminal({spawn(){attempts++;throw Error('Access denied');}},'cmd',[],options,'win32'),/Access denied/);
 assert.equal(attempts,1);
 assert.throws(()=>spawnNativeTerminal(pty,'sh',[],options,'linux'),/Cannot launch/);
});

test('the Windows terminal relay drains its last output and releases its worker on EOF',{timeout:8000},async t=>{
 // The pinned node-pty listener uses only Node sockets and a worker. Exercise
 // the actual listener on every OS, in addition to the native Windows shell test.
 const {ConoutConnection}=await import('../frontend/gloom-app/node_modules/node-pty/lib/windowsConoutConnection.js');
 const win=process.platform==='win32';
 const dir=win?null:await mkdtemp('/tmp/natsum-pty-');
 const address=win?'\\\\.\\pipe\\natsum-pty-'+randomUUID():join(dir,'output');
 const server=createServer();
 const output=new Socket();
 let relay,sender;
 t.after(async()=>{
  sender?.destroy();
  output.destroy();
  server.close();
  if(relay?._worker.threadId>0)await relay._worker.terminate();
  if(dir)await rm(dir,{recursive:true,force:true});
 });
 server.listen(address);
 await once(server,'listening');
 const connected=once(server,'connection');
 relay=new ConoutConnection(address,true);
 relay.onReady(()=>relay.connectSocket(output));
 const ready=once(output,'connect');
 [sender]=await connected;
 await ready;
 const input=new Socket();
 const terminal={_agent:{_conoutSocketWorker:relay,inSocket:input},onExit:fn=>output.once('close',fn)};
 const instance=spawnNativeTerminal({spawn:()=>terminal},'cmd.exe',[],{useConptyDll:true},'win32');
 assert.equal(instance,terminal);
 const exited=once(relay._worker,'exit');
 let received='';
 output.setEncoding('utf8').on('data',text=>{received+=text;});
 sender.end('完成\n');
 await exited;
 assert.equal(received,'完成\n');
 assert.equal(input.destroyed,true);
});

test('Windows workspace roots survive mobile navigation, UTF-8 headers and file selection',t=>{
 const root='C:\\Users\\小林\\Natsum 工作区';
 const previous=globalThis.window;
 t.after(()=>{ if(previous===undefined) delete globalThis.window; else globalThis.window=previous; });
 globalThis.window={location:{href:'https://example.test/natsum/'}};
 window.location.href=workspaceNavigationUrl(root,'first');
 assert.equal(selectedWorkspace(),root);
 assert.deepEqual(workspaceHeaders(),{'X-Natsum-Workspace':encodeURIComponent(root)});
 assert.equal(workspaceChild(root,'c:/Users/小林/Natsum 工作区/测试/文件.md'),'测试/文件.md');
 assert.equal(workspaceChild(root,root),'');
 assert.equal(workspaceChild(root,'目录\\文件.png'),'目录/文件.png');
 for(const path of ['../escape','..\\escape',root+'2\\secret','D:/elsewhere','C:relative','C:/work:stream','\\\\?\\C:\\test','/etc/test']){
   assert.equal(workspaceChild(root,path),undefined,path);
 }
 for(const invalid of ['C:folder','C:/dir/../a','C:\\foo:stream','\\\\.\\pipe\\test','//server/share','/a/../b',null,1]){
   assert.equal(isWorkspaceRoot(invalid),false);
 }
 assert.equal(workspaceChild('/Users/Project','/Users/Project/文件'),'文件');
 assert.equal(workspaceChild('/Users/Project','/Users/project/文件'),undefined);
 assert.equal(workspaceChild('/Users/Project','C:/outside'),undefined);
 assert.equal(workspaceChild('/Users/Project','.'),'');
});
