// Original Gloom UI -> real Natsum HTTP -> original SQLite project service. No model requests.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core');
const {spawn}=require('node:child_process');
const fs=require('node:fs/promises'),path=require('node:path'),assert=require('node:assert/strict'),readline=require('node:readline');
const root=path.resolve(__dirname,'..'),dist=process.env.NATSUM_PROJECT_DIST||'/tmp/natsum-project-fix-dist';
const report={checks:[],pageErrors:[],requests:[],external:[]};
const fixture=String.raw`
import json,sys,tempfile,socket,threading
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'backend/natsum-service'))
from service import Server,Workspace
from history import History
from omlx import OmlxBridge
with tempfile.TemporaryDirectory(prefix='natsum-project-browser-') as tmp:
 root=Path(tmp).resolve();launch=root/'launch';other=root/'other';launch.mkdir();other.mkdir()
 (other/'source.txt').write_text('synthetic source remains')
 private=root/'state';private.mkdir();filename=str(private/'history.sqlite')
 seed=History(filename,str(other),None)
 turn={'id':'synthetic-turn','text':'Synthetic request','answer':'Synthetic answer','reasoning':'','model':'fixture-model','provider':'oMLX','started':100,'ended':200,'state':'completedSuccess'}
 seed.call({'op':'append','sessionId':'synthetic-session','expectedTurnCount':0,'turn':turn});seed.close()
 sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
 bridge=OmlxBridge(1,'','','');bridge.models=lambda:[{'id':'fixture-model','name':'Synthetic model','provider':'oMLX','loaded':True,'efforts':['high'],'defaultEffort':'high','contextWindow':262144,'maxOutputTokens':65536,'service':'omlx'}]
 workspace=Workspace(str(launch));frontend=Workspace(sys.argv[1])
 server=Server(port,workspace,'http://127.0.0.1:'+str(port),frontend=frontend,omlx=bridge,title_provider=lambda _:None)
 server.data_root=str(private);server.history=History(filename,str(launch),None)
 thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
 print(json.dumps({'origin':server.origin,'launch':str(launch),'other':str(other)}),flush=True)
 try:sys.stdin.read()
 finally:
  server.shutdown();server.server_close();thread.join()
  if server.local_features:server.local_features.close()
  if server.terminals:server.terminals.close()
  server.history.close();workspace.close();frontend.close()
`;
async function main(){
 const output=path.join(root,'reports/projects-browser');await fs.mkdir(output,{recursive:true});
 await fs.cp(path.join(root,'frontend/dumps-host/public'),path.join(dist,'assets/dumps'),{recursive:true});
 const host=spawn('python3',['-u','-c',fixture,dist],{cwd:root,stdio:['pipe','pipe','pipe']});let stderr='';host.stderr.on('data',b=>stderr+=b);
 let browser;
 try{
  const info=await Promise.race([new Promise((resolve,reject)=>{readline.createInterface({input:host.stdout}).once('line',line=>{try{resolve(JSON.parse(line))}catch(error){reject(error)}});host.once('exit',code=>reject(new Error('fixture exit '+code+' '+stderr)))}),new Promise((_,reject)=>setTimeout(()=>reject(new Error('fixture startup timeout '+stderr)),10000))]);
  browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']});
  const context=await browser.newContext({viewport:{width:1440,height:900},locale:'zh-CN',serviceWorkers:'block'}),page=await context.newPage();page.setDefaultTimeout(10000);
  page.on('pageerror',error=>report.pageErrors.push(error.message));
  await page.route('**/*',route=>{const req=route.request(),url=new URL(req.url());if(url.origin!==info.origin){report.external.push(url.origin);return route.abort()}
   if(url.pathname.startsWith('/natsum-files/')){const body=req.postDataJSON()||{};report.requests.push({path:url.pathname,service:body.service,method:body.method,event:body.args?.[0]?.event,eventOwner:body.args?.[0]?.service,workspace:req.headers()['x-natsum-workspace']});assert(!url.pathname.endsWith('/chat'),'no model inference')}
   return route.continue();});
  await page.goto(info.origin,{waitUntil:'domcontentloaded'});
  await page.getByTestId('virtual-project-row').filter({hasText:'launch'}).waitFor();
  await page.getByTestId('terminal-toggle').click();
  const terminal=page.locator('section[data-testid=terminal]');await terminal.waitFor();
  await terminal.locator('.xterm-screen').click();
  await page.keyboard.type("printf 'RPC_TERMINAL_OK' > terminal-proof.txt");await page.keyboard.press('Enter');
  let proof;for(let attempt=0;attempt<60;attempt++){proof=await fs.readFile(path.join(info.launch,'terminal-proof.txt'),'utf8').catch(()=>undefined);if(proof)break;await new Promise(resolve=>setTimeout(resolve,100));}
  assert.equal(proof,'RPC_TERMINAL_OK');
  assert(report.requests.some(req=>req.service==='terminal'&&req.method==='create'));
  assert(report.requests.some(req=>req.service==='events'&&req.method==='subscribe'&&req.eventOwner==='terminal'&&req.event==='onDynamicData'));
  await terminal.getByTestId('terminal-close-button').click();
  await page.getByTestId('terminal-toggle').click();
  report.checks.push('original TerminalPanel keyboard input reaches original node-pty shell and dynamic data event subscription');
  await page.getByTestId('virtual-project-add').click();
  await page.getByTestId('virtual-project-name').fill('Synthetic Project');
  await page.getByTestId('virtual-project-browse').click();
  const directory=page.getByTestId('virtual-project-directory-browser');
  await directory.getByRole('textbox').fill(info.other);
  await Promise.all([page.waitForResponse(response=>response.url().endsWith('/gloom')&&response.request().postDataJSON()?.method==='readDirectory'&&response.request().postDataJSON()?.args?.[0]?.path===info.other),directory.getByRole('textbox').press('Enter')]);
  await page.getByTestId('directory-browser-confirm').click();
  await page.getByTestId('virtual-project-save').click();
  await page.getByTestId('project-folder-trust-confirm').click();
  let row=page.getByTestId('virtual-project-row').filter({hasText:'Synthetic Project'});await row.waitFor();
  report.checks.push('original directory browser adds real local directory through Gloom ProjectService and SQLite');
  await row.hover();await row.getByTestId('virtual-project-create-task').click();
  await page.waitForURL(url=>url.searchParams.get('workspace')===info.other);
  await page.getByTestId('virtual-project-row').filter({hasText:'Synthetic Project'}).waitFor();
  const actual=await page.evaluate(async()=>{const workspace=new URL(location.href).searchParams.get('workspace');const response=await fetch('/natsum-files/v1/workspace/info',{method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Workspace':encodeURIComponent(workspace)},body:'{}'});return (await response.json()).value.root;});
  assert.equal(actual,info.other);
  row=page.getByTestId('virtual-project-row').filter({hasText:'Synthetic Project'});await row.hover();
  const fileRead=page.waitForResponse(response=>response.url().endsWith('/files/readdir')&&response.request().headers()['x-natsum-workspace']===encodeURIComponent(info.other));
  await row.getByTestId('virtual-project-files').click();await fileRead;
  assert(report.requests.some(req=>req.path.endsWith('/files/readdir')&&req.workspace===encodeURIComponent(info.other)));
  report.checks.push('opening project rebuilds controller; actual HTTP workspace and file requests use selected directory');
  row=page.getByTestId('virtual-project-row').filter({hasText:'Synthetic Project'});await row.hover();await row.getByTestId('virtual-project-menu').click();
  await page.getByTestId('virtual-project-edit').click();await page.getByTestId('virtual-project-name').fill('Renamed Project');await page.getByTestId('virtual-project-save').click();
  await page.getByTestId('virtual-project-row').filter({hasText:'Renamed Project'}).waitFor();await page.reload({waitUntil:'domcontentloaded'});
  row=page.getByTestId('virtual-project-row').filter({hasText:'Renamed Project'});await row.waitFor();
  report.checks.push('project rename persists after real page reload');
  await row.hover();await row.getByTestId('virtual-project-menu').click();await page.getByTestId('virtual-project-delete').click();
  await page.waitForURL(url=>url.searchParams.get('workspace')===info.launch);
  await page.getByTestId('virtual-project-row').filter({hasText:'launch'}).waitFor();assert.equal(await page.getByTestId('virtual-project-row').filter({hasText:'Renamed Project'}).count(),0);
  assert.equal(await fs.readFile(path.join(info.other,'source.txt'),'utf8'),'synthetic source remains');
  const retained=await page.evaluate(async other=>{
   const call=async(method,args)=>{const response=await fetch('/natsum-files/v1/natsum/gloom',{method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Intent':'1'},body:JSON.stringify({service:'project',method,args})});const body=await response.json();if(!response.ok)throw Error(JSON.stringify(body));return body.value};
   const tree=await call('readTree',[{includeDeleted:true}]);const project=tree.projects.find(project=>project.roots.some(root=>root.rootPath===other));const task=tree.tasks.find(task=>task.taskId==='synthetic-session');return {deleted:project.deleted,task:task?.taskId,projectId:task?.projectId,id:project.id};
  },info.other);assert.equal(retained.deleted,true);assert.equal(retained.task,'synthetic-session');assert.equal(retained.projectId,retained.id);
  report.checks.push('remove uses original soft deletion, returns to default workspace, preserves source and synthetic historical task');
  assert.deepEqual(report.pageErrors,[]);assert.deepEqual(report.external,[]);report.ok=true;
  await page.screenshot({path:path.join(output,'removed-project.png')});
 }finally{
  if(browser)await browser.close();host.stdin.end();await new Promise(resolve=>host.once('exit',resolve));
  report.fixtureStderr=stderr;await fs.writeFile(path.join(output,'result.json'),JSON.stringify(report,null,2)+'\n');
 }
}
main().then(()=>process.stdout.write(JSON.stringify({ok:report.ok,checks:report.checks,pageErrors:report.pageErrors,external:report.external})+'\n')).catch(error=>{console.error(error);process.exitCode=1;});
