// Original Gloom UI -> real Natsum HTTP -> original SQLite project service. Only explicit workflow/idle runs invoke the selected model.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core');
const {spawn}=require('node:child_process');
const fs=require('node:fs/promises'),path=require('node:path'),assert=require('node:assert/strict'),readline=require('node:readline');
const root=path.resolve(__dirname,'..'),dist=process.env.NATSUM_PROJECT_DIST||'/tmp/natsum-project-fix-dist';
const report={checks:[],pageErrors:[],requests:[],external:[]};
const fixture=String.raw`
import json,sys,tempfile,socket,threading,time,os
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
 # Independent sessions exercise the same renderer and real SQLite store for all seven executors.
 seed=History(filename,str(launch),None)
 started=int(time.time()*1000)-60000
 for kernel in ('pi','dsh','zcode','loop','codex','claude','opencode'):
  projected=dict(turn,id='reply-'+kernel,executor=kernel,requestedExecutor=kernel,
      text='Request '+kernel,answer='Answer '+kernel,started=started,ended=started+14000,
      usage={'prompt_tokens':14400,'cached_tokens':9300,'completion_tokens':640,'total_tokens':15040,
             'total_time':11,'tool_duration':3,'model_steps':2,'last_prompt_tokens':11100,'last_completion_tokens':430,
             'generation_tokens_per_second':67.8,'contextBreakdown':{'systemTokens':1200,'toolsTokens':2800,'messageTokens':7530}},
      tools=[{'id':'read','name':'read_file','input':{'path':'source.txt'},'result':'sample','state':'succeeded'},
             {'id':'shell','name':'exec_command','input':{'cmd':'pwd'},'result':'example','state':'succeeded'}])
  if kernel=='codex':
   projected['tools'].append({'id':'team-child','name':'Agent','input':{'description':'Review calc.py','subagent_type':'Reviewer'},'result':'Review complete','state':'succeeded'})
  if kernel=='pi':
   projected['tools'].append({'id':'edit','name':'edit','input':{'path':'probe.py'},'result':'updated','state':'succeeded',
       'observedEdits':[{'path':'probe.py','patches':[dict(oldStart=1,oldLines=1,newStart=1,newLines=1,lines=['-return n + 2','+return n * 2'])]}]})
  seed.call({'op':'append','sessionId':'check-'+kernel,'expectedTurnCount':0,'turn':projected})
 seed.close()
 sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
 bridge=OmlxBridge(1,'','','');bridge.models=lambda:[{'id':'fixture-model','name':'Synthetic model','provider':'oMLX','loaded':True,'loading':False,'efforts':['high'],'defaultEffort':'high','contextWindow':262144,'maxOutputTokens':65536,'service':'omlx'}]
 if os.getenv('NATSUM_WORKFLOW_KERNEL') or os.getenv('NATSUM_IDLE_UI'):
  from model_services import LocalModelServices
  os.environ['NATSUM_DATA_ROOT']=str(private)
  config=Path.home()/'Library/Application Support/Natsum/desktop.json'
  os.environ['NATSUM_SERVICES_CONFIG']=str(config)
  config=json.loads(config.read_text())
  bridge=LocalModelServices(config.get('omlxPort',8000),config['omlxSettings'],config['modelCatalog'],config['modelPolicy'])
  (launch/'sample.txt').write_text("Natsum 37")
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
 const output=process.env.NATSUM_PROJECT_REPORT||path.join(root,'reports/projects-browser');await fs.mkdir(output,{recursive:true});
 await fs.cp(path.join(root,'frontend/dumps-host/public'),path.join(dist,'assets/dumps'),{recursive:true});
 const host=spawn('python3',['-u','-c',fixture,dist],{cwd:root,stdio:['pipe','pipe','pipe']});let stderr='';host.stderr.on('data',b=>stderr+=b);
 let browser;
 try{
  const info=await Promise.race([new Promise((resolve,reject)=>{readline.createInterface({input:host.stdout}).once('line',line=>{try{resolve(JSON.parse(line))}catch(error){reject(error)}});host.once('exit',code=>reject(new Error('fixture exit '+code+' '+stderr)))}),new Promise((_,reject)=>setTimeout(()=>reject(new Error('fixture startup timeout '+stderr)),10000))]);
  browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']});
  const context=await browser.newContext({viewport:{width:1440,height:900},locale:'zh-CN',serviceWorkers:'block'}),page=await context.newPage();page.setDefaultTimeout(10000);
  page.on('pageerror',error=>{report.pageErrors.push(error.message);console.error('Renderer:',error.message.slice(0,180))})
  if(process.env.NATSUM_BROWSER_DEBUG){
   const failedRequests=new Set()
   page.on('response',res=>{
    const url=new URL(res.url())
    if(!url.pathname.startsWith('/natsum-files/'))return
    const body=res.request().postDataJSON()||{}
    if(res.status()>=400){const name=[res.status(),url.pathname.split('/').pop(),body.service,body.method||body.op].join(' ')
      if(!failedRequests.has(name))console.log('failed endpoint',name)
      failedRequests.add(name)
    }
    if(body.op==='snapshot'&&!body.sessionId)res.json().then(r=>console.log('snapshot',JSON.stringify(r.value?.runs?.map(t=>[t.executor,t.state,t.sequence])),r.value?.historyRevision)).catch(()=>{})
   })
   page.on('console',msg=>{if(/natsum|[Ww]orkflow|[Aa]utomations|工作流/.test(msg.text())||msg.type()==='error'&&!msg.text().includes('Failed to load resource'))console.log(msg.text().slice(0,190))})
   await page.addInitScript(()=>document.addEventListener('click',event=>console.log('natsum-click',event.target.closest('button,[data-testid]')?.outerHTML.slice(0,160)),true))
  }
  await page.route('**/*',async route=>{const req=route.request(),url=new URL(req.url());if(url.origin!==info.origin){report.external.push(url.origin);return route.abort()}
   if(url.pathname.startsWith('/natsum-files/')){const body=req.postDataJSON()||{};report.requests.push({path:url.pathname,executor:body.executor,service:body.service,method:body.method,event:body.args?.[0]?.event,eventOwner:body.args?.[0]?.service,workspace:req.headers()['x-natsum-workspace']});if(body.op==='launchSaved')console.log('Workflow target',JSON.stringify([body.executor,body.selection]));if(url.pathname.endsWith('/chat'))assert(process.env.NATSUM_WORKFLOW_KERNEL&&body.task==='workflow'&&body.provider==='oMLX','only opt-in local workflow inference');
    // Force uneven transport latency. Keystrokes reaching the original PTY must still be ordered.
    if(body.service==='terminal'&&body.method==='write'&&body.args?.[0]?.data==='m')await new Promise(resolve=>setTimeout(resolve,55));
   }
   return route.continue();});
  await page.goto(info.origin,{waitUntil:'domcontentloaded'});
  const skip=page.getByText('跳过',{exact:true}).first();
  await skip.or(page.getByTestId('virtual-project-add')).first().waitFor();
  for(let i=0;i<3;i++){
   if(!await skip.isVisible())break;
   await skip.click();await skip.waitFor({state:'hidden',timeout:2000}).catch(()=>{});
  }
  if(process.env.NATSUM_IDLE_UI){
    const id=s=>page.getByTestId('offpeak-'+s).first()
    await page.getByText('自动化',{exact:true}).first().click()
    await id('tab').or(id('create-button')).first().waitFor({timeout:7000})
    if(!await id('create-button').isVisible())await id('tab').click()
    await id('create-button').click({timeout:5000})
    await id('form-title').fill('临时验收')
    await id('form-instructions').fill('只读 sample.txt，回复里面的数字。')
    const created=page.waitForResponse(r=>r.url().endsWith('/gloom')&&r.request().postDataJSON()?.method==='createTask',{timeout:10000})
    await id('edit-submit').click({timeout:6000})
    const entry=(await (await created).json()).value
    assert(entry?.ok)
    const record=await page.evaluate(async ident=>{
      for(let i=0;i<160;i++){
       const response=await fetch('/natsum-files/v1/natsum/gloom',{method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Intent':'1'},body:JSON.stringify({service:'offPeakTask',method:'get',args:[ident]})})
       const {value}=await response.json()
       if(!['queued','running'].includes(value.status))return value
       await new Promise(r=>setTimeout(r,500))
      }
    },entry.task.offPeakTaskId)
    assert.equal(record?.status,'completed',record?.failureReason)
    report.checks.push('Gloom idle submission, native execution and status completed')
    assert.deepEqual(report.pageErrors,[]);report.ok=true;return
  }
  if(process.env.NATSUM_WORKFLOW_KERNEL){
   const source='/* gloom-workflow\ndescription: 读取工作区文本，抽取与复核数值并生成 Markdown\n*/\nartifact.table("checks", {title: "复核记录", columns: [{field: "out",label:"复核值"}]});\nphase("读取");\nconst reader = agent("读取员", "You extract a number. Respond only with that number.");\nconst reviewer = agent("复核员", "Add five to the provided number. Respond only with the resulting number.");\nconst text = await files.read("sample.txt");\nconst n = await reader.ask("Extract the single integer from the inline string below. No tools or file access required. Respond with only the digits. Input: " + text);\nphase("复核");\nconst result = await reviewer.ask("Add 5 to this integer without tools. Respond with only the digits. Input: " + n);\nreport({out:result},"checks");\nawait artifact.markdown("total", result, {title:"计算结果",primary:true});\nreturn result;\n'
   const kernel=process.env.NATSUM_WORKFLOW_KERNEL
   const names={dsh:/DSH|DeepSeek/i,claude:/Claude/i,loop:/^Loop\b/i,zcode:/ZCode/i,pi:/^Pi\b/i,opencode:/OpenCode/i,codex:/Codex/i}
   await page.getByTestId('natsum-executor').first().click()
   await page.getByRole('option',{name:names[kernel]}).first().click()
   await page.getByTestId('chat-attachment-button').first().click()
   await page.getByTestId('chat-composer-session-action-workflow').click()
   await page.getByTestId('workflow-import-file').waitFor({state:'attached'})
   assert.equal(await page.locator('[data-testid=natsum-workflow-panel],[data-testid=natsum-workflow-source]').count(),0)
   await page.getByTestId('workflow-import-file').setInputFiles({name:'natsum-check.dwf.ts',mimeType:'text/plain',buffer:Buffer.from(source)})
   const run=page.locator('[data-testid^="workflow-card-run"][data-testid*="natsum-check"]').first()
   await run.waitFor({timeout:15000})
   assert(!await page.getByText('Unsupported service event',{exact:true}).count())
   await page.screenshot({path:path.join(output,'hub.png')})
   await run.click()
   const submit=page.getByTestId('workflow-launch-submit')
   const approve=page.getByRole('button',{name:/允许并运行/})
   await submit.or(approve).first().waitFor()
   await page.screenshot({path:path.join(output,'launch.png')})
   const started=page.waitForResponse(r=>r.url().endsWith('/workflow')&&r.request().postDataJSON()?.op==='launchSaved',{timeout:20000})
   if(await submit.isVisible())await submit.click()
   await approve.click()
   const response=await started, ack=await response.json()
   assert(response.ok(),JSON.stringify(ack))
   const cancelling=process.env.NATSUM_TEST_CANCEL==='1'
   if(cancelling){
    const command=page.waitForResponse(r=>r.url().endsWith('/gloom')&&r.request().postDataJSON()?.args?.[0]?.envelope?.type==='cancelBackgroundWork')
    await page.getByTestId('workflow-digest-cancel').first().click({timeout:10000})
    const result=await (await command).json()
    assert.equal(result.value?.status,'accepted',JSON.stringify(result))
   }
   const status=await page.evaluate(async({sessionId,runId,workspacePath})=>{
     const rpc=async(action,body)=>(await (await fetch('/natsum-files/v1/natsum/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Intent':'1'},body:JSON.stringify(body)})).json()).value
     for(let i=0;i<240;i++){
       const snap=await rpc('runs',{op:'snapshot',sessionId})
       const rows=await rpc('gloom',{service:'agent',method:'listSavedWorkflowRuns',args:[{workspacePath,scope:'project',limit:20}]})
       const run=rows?.runs.find(r=>r.runId===runId)
       if(run&&['completed','errored','stopped'].includes(run.status))
         return {run,steps:snap.runs.filter(t=>t.workflowStep?.runId===runId).map(t=>[t.executor,t.state,t.answer.trim(),...(t.error?[t.error]:[])])}
       await new Promise(r=>setTimeout(r,500))
     }
   },{...ack.value,workspacePath:info.launch})
   console.log('Saved workflow',status?.run.status,JSON.stringify(status?.steps))
   if(cancelling){
    assert.equal(status?.run.status,'stopped',JSON.stringify(status))
    assert.equal(status.run.stopReason,'user')
    assert.equal(status.steps.length,1)
    assert.equal(status.steps[0][1],'completedInterrupted')
    await page.locator('[data-workflow-run-status=stopped]').first().waitFor()
    report.checks.push(kernel+' cancelled from native run card; no follow-up step')
    assert.deepEqual(report.pageErrors,[])
    report.ok=true;return
   }
   assert.equal(status?.run.status,'completed',JSON.stringify(status))
   assert.equal(status.steps.length,2)
   assert(status.steps.every(s=>s[0]===kernel&&s[1]==='completedSuccess'))
   assert(status.steps.some(s=>/^(?:42|\*\*42\*\*)$/.test(s[2])))
   await page.waitForFunction(()=>document.body.innerText.includes('42'),null,{timeout:12000})
   const facts=await page.evaluate(async ({sessionId,runId,executor})=>{
    const rpc=async(method,p={})=>{
     const r=await fetch('/natsum-files/v1/natsum/gloom',{method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Intent':'1'},body:JSON.stringify({service:'agent',executor,method,args:[{sessionId,runId,...p}]})})
     return r.json()
    }
    const files=await rpc('conversationWorkflowRunArtifactsV4')
    const bytes=await rpc('conversationWorkflowRunArtifactReadV4',{artifactId:'total',version:1,offset:0,limit:2048})
    const table=await rpc('conversationWorkflowRunArtifactDataV4',{artifactId:'checks',fields:['out']})
    return {files:files.value?.artifacts.map(f=>f.id),row:table.value?.items?.[0],text:bytes.value?atob(bytes.value.dataBase64):bytes.error}
   },{...ack.value,executor:kernel})
   assert.deepEqual(facts.files,['total','checks'],JSON.stringify(facts))
   assert.match(facts.row?.fields?.out??'',/42/,JSON.stringify(facts))
   assert(!('item' in facts.row))
   assert.match(facts.text,/42/)
   const digest=page.locator('[data-workflow-run-digest=true][data-workflow-run-status=completed][data-expanded]').first()
   await digest.waitFor({timeout:8000})
   await page.screenshot({path:path.join(output,'done.png')})
   await page.getByText('自动化',{exact:true}).first().click()
   await page.getByText('工作流',{exact:true}).first().click()
   await page.getByText('natsum-check',{exact:true}).first().click({timeout:8000})
   const chips=page.getByTestId('workflow-detail-artifacts').getByTestId('workflow-run-artifact-chip')
   const chip=chips.filter({hasText:'计算结果'}).first()
   await chip.waitFor()
   await page.screenshot({path:path.join(output,'details.png')})
   await chip.evaluate(async node=>{await Promise.all(node.getAnimations({subtree:true}).filter(a=>a.effect?.getTiming().iterations===1).map(a=>a.finished.catch(()=>{})))})
   await chip.click({timeout:10000})
   const preview=page.getByTestId('workflow-artifact-pane')
   await preview.waitFor({timeout:10000})
   await preview.getByText(/42/).first().waitFor({timeout:8000})
   await page.screenshot({path:path.join(output,'artifact.png')})
   await page.getByTestId('workflow-digest-artifact').filter({hasText:'复核记录'}).first().click()
   const tableView=page.getByTestId('workflow-artifact-pane').filter({visible:true}).last()
   await tableView.getByText('复核值',{exact:true}).first().waitFor()
   await tableView.getByText('42',{exact:true}).first().waitFor()
   await page.screenshot({path:path.join(output,'table.png')})
   report.checks.push(kernel+' native hub import, launch, two actors and saved run with result 42')
   assert.deepEqual(report.pageErrors,[]);report.ok=true;return
  }
  await page.getByTestId('terminal-toggle').click();
  const terminal=page.locator('section[data-testid=terminal]');await terminal.waitFor();
  await page.waitForFunction(()=>document.querySelector('section[data-testid=terminal] .xterm-rows')?.innerText.trim().length>0 || document.querySelector('section[data-testid=terminal] .xterm-cursor-layer'),null,{timeout:7000})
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
  await page.screenshot({path:path.join(output,'removed-project.png')});
  for(const kernel of ['dsh','zcode','loop','codex','claude','opencode','pi']){
   await page.goto(info.origin+'/?session=check-'+kernel,{waitUntil:'domcontentloaded'});
   await page.getByText('Answer '+kernel,{exact:true}).first().waitFor();
   await page.getByTestId('chat-attachment-button').first().click()
   const plan=page.getByTestId('chat-composer-session-action-plan')
   const workflow=page.getByTestId('chat-composer-session-action-workflow')
   await workflow.waitFor({state:'visible',timeout:5000})
   if(kernel==='pi')assert.equal(await plan.count(),0)
   else {
     await plan.waitFor({state:'visible',timeout:5000})
     if(kernel==='dsh'){
       await workflow.click()
       await page.getByTestId('workflows-empty').waitFor({timeout:8000})
       await page.getByText('Request dsh',{exact:true}).first().click()
       await page.getByTestId('chat-attachment-button').first().click()
     }
     const changed=page.waitForResponse(r=>r.url().endsWith('/natsum/modes') && r.request().postDataJSON()?.op==='plan',{timeout:6000})
     await plan.click()
     assert.equal((await (await changed).json()).value.plan.active,true)
   }
   await page.keyboard.press('Escape')
   const usage=page.locator('[data-natsum-turn-usage="icon"]');
   assert.equal(await usage.innerText(),'');
   await usage.click();
   await page.locator('[data-natsum-stat-panel="usage"]').waitFor();
   await page.keyboard.press('Escape');
   await page.getByText(/已工作/).first().click();
   await page.getByText(/已查阅 1 项，已执行 1 命令/).first().waitFor();
   const controls=page.locator('[data-natsum-composer-stats] button');
   assert.equal(await controls.count(),4);
   for(const button of await controls.all()){
    await button.click();
    await page.locator('[role=dialog]:visible').first().waitFor();
    await page.keyboard.press('Escape');
   }
   if(kernel==='codex'){
     await page.getByTestId('natsum-view-tab-team').click()
     await page.locator('[data-team-task="team-child"]').first().waitFor({state:'visible',timeout:7000})
     report.checks.push('Dumps team board renders Codex agent event')
   }
   for(const view of ['trajectory','stats','conversation'])await page.getByTestId('natsum-view-tab-'+view).click();
   if(kernel==='pi'){
     await page.getByText(/1\s*个文件已更改/).first().click({timeout:6000})
     await page.waitForFunction(()=>document.body.innerText.includes('probe.py'),null,{timeout:5000})
     assert(report.requests.some(r=>r.method==='conversationFileChangesV4'),'native change query')
     report.checks.push('Native file change summary resolves the edited path from SQLite')
   }
   report.checks.push(kernel+' history renders collapsible tool rows, icon usage, composer details and session tabs');
  }
  const forkReply=page.waitForResponse(reply=>reply.url().endsWith('/gloom')&&reply.request().postDataJSON()?.method==='sendConversationCommandV4');
  await page.getByRole('button',{name:/分叉|分支/}).first().click();
  const fork=(await (await forkReply).json()).value?.result;
  assert.equal(fork?.type,'forkAssistant');
  assert(fork?.sessionId&&fork.sessionId!=='check-pi');
  await page.getByText(/· 分支/).first().waitFor();
  report.checks.push('a fork persists as a separate session');
  assert(report.requests.some(row=>row.method==='pollBatch'));
  assert.deepEqual(report.pageErrors,[]);assert.deepEqual(report.external,[]);report.ok=true;
 }catch(error){
  const page=browser?.contexts()[0]?.pages()[0];
  console.error(String(error).slice(0,500))
  if(page&&process.env.NATSUM_BROWSER_DEBUG)console.log('ui status',await page.evaluate(()=>[location.search,document.querySelector('[data-workflow-run-digest]')?.dataset?.workflowRunStatus,document.querySelectorAll('[data-testid=workflow-artifact-pane]').length]))
  if(page)await page.screenshot({path:path.join(output,'failure.png')}).catch(()=>{});
  throw error;
 }finally{
  if(browser)await browser.close();host.stdin.end();await new Promise(resolve=>host.once('exit',resolve));
  report.fixtureStderr=stderr;await fs.writeFile(path.join(output,'result.json'),JSON.stringify(report,null,2)+'\n');
 }
}
main().then(()=>process.stdout.write(JSON.stringify({ok:report.ok,checks:report.checks,pageErrors:report.pageErrors,external:report.external})+'\n')).catch(error=>{console.error(error);process.exitCode=1;});
