// Built UI + isolated Natsum service, SQLite, account bridge and local HTTP site fixture.
// Model catalogs, device state, native stream frames and title suggestions are test data.
// NATSUM_PROJECT_DIST, NATSUM_PROJECT_REPORT, NATSUM_CHROME, NATSUM_TEST_PYTHON override defaults.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core')
const fs=require('node:fs/promises'),path=require('node:path'),http=require('node:http'),assert=require('node:assert/strict')
const project=path.resolve(__dirname,'..'),out=process.env.NATSUM_PROJECT_REPORT||path.join(project,'reports/kernel-ui-browser')
const dist=path.resolve(process.env.NATSUM_PROJECT_DIST||path.join(project,'frontend/gloom-app/natsum-web-dist'))
const {spawn}=require('node:child_process')
const {once}=require('node:events')
const {createInterface}=require('node:readline')
const fixture=String.raw`
import json,os,sys,tempfile,threading
from pathlib import Path
with tempfile.TemporaryDirectory(prefix='natsum-kernel-browser-') as home:
 root=Path(home)
 os.environ.update(HOME=home,NATSUM_DATA_ROOT=str(root/'data'),XDG_CONFIG_HOME=str(root/'.config'),
                   NATSUM_SERVICES_CONFIG=str(root/'services.json'))
 sys.path[:0]=['backend/natsum-service','tests']
 from test_native_services import NativeServicesTests
 from test_deeksuck_auth import FakeDeekSuck,DeekSuckBridge,ThreadingHTTPServer
 from local_services import parse_endpoint
 from service import _runs_of
 api=NativeServicesTests()
 class BrowserSite(FakeDeekSuck):
  def do_GET(self):
   path=self.path.partition('?')[0]
   if path=='/api/harness/client/info':
    return self.reply(200,dict(origin='http://127.0.0.1:'+str(self.server.server_port)))
   if path=='/api/harness/client/configs':
    return self.reply(200,dict(code=0,data=dict(configs=dict(clientConfigRefreshIntervalSeconds=600))))
   super().do_GET()
 site=ThreadingHTTPServer(('127.0.0.1',0),BrowserSite)
 site.active=False;site.calls=[]
 thread=threading.Thread(target=site.serve_forever,daemon=True);thread.start()
 try:
  api.setUp()
  title={}
  def suggest(text):
   title['calls']=title.get('calls',0)+1
   return title['text']
  api.server.title_provider=suggest
  runs=_runs_of(api.server)
  api.server.deeksuck=DeekSuckBridge(site.server_port)
  api.server.deeksuck.target=lambda:parse_endpoint('http://127.0.0.1:'+str(site.server_port))
  print(json.dumps(dict(origin=api.server.origin,workspace=str(api.work))),flush=True)
  for row in sys.stdin:
   assert site.calls.count(('POST','/api/login'))==1
   assert ('GET','/api/session') in site.calls
   assert site.calls.count(('POST','/api/logout'))==1 and not site.active
   data=json.loads(row)
   turn=data['turn']
   assert turn['sessionId']=='shared-session' and turn['requestId']=='shared-run'
   record={key:turn[key] for key in ['id','text','answer','reasoning','model','provider','started','ended','state','tools','executor']}
   api.server.history.call(dict(op='append',sessionId=turn['sessionId'],turn=record,expectedTurnCount=0))
   title['text']=data['title']
   with runs.lock:previous=runs.history_revision
   api.server.titles.queue(turn['sessionId'],record)
   with runs.lock:
    assert runs.lock.wait_for(lambda:runs.history_revision>previous,timeout=5)
   print(json.dumps(api.server.history.call(dict(op='list'))),flush=True)
  if title:
   result=api.server.history.call(dict(op='list'))['sessions']
   assert title['calls']==1 and len(result)==1 and result[0]['turnCount']==1
   assert result[0]['title']==title['text']
  assert not api.model.calls
 finally:
  api.doCleanups()
  site.shutdown();site.server_close();thread.join()
`
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.json':'application/json','.woff2':'font/woff2'}
const facts={checks:[],pageErrors:[],external:[],modelRequests:0,accountRequests:0}
async function main(){
 await fs.mkdir(out,{recursive:true})
 const clientModule=await require('../frontend/gloom-app/node_modules/esbuild').build({stdin:{contents:`export {requestLocal} from './natsum-chat.ts';export {supportsKernelFeature} from './natsum-capabilities.ts';export {createNatsumFullServiceProxy} from './natsum-full-service-proxy.ts'`,resolveDir:path.join(project,'frontend/gloom-app/packages/web/src')},bundle:true,platform:'browser',format:'esm',write:false})
 let host,hostInfo,hostExit,serverRun,serverHistoryRevision=0,serverTitle=''
 const subscribers=new Set()
 const executors=await Promise.all(Object.entries({pi:'Pi',dsh:'DSH',claude:'Claude',codex:'Codex',opencode:'OpenCode',loop:'Loop',zcode:'ZCode'}).map(async ([id,name])=>({id,name,ready:true,capabilities:JSON.parse(await fs.readFile(path.join(project,'backend/natsum-'+id+'/capabilities.json'),'utf8'))})))
 const server=http.createServer(async(req,res)=>{
  const url=new URL(req.url,'http://localhost'),pathname=url.pathname.replace(/^\/natsum(?=\/)/,''),name=pathname==='/'?'/natsum.html':decodeURIComponent(pathname)
  if(pathname==='/test-client.mjs'){res.writeHead(200,{'Content-Type':'text/javascript'});res.end(clientModule.outputFiles[0].text);return}
  if(pathname==='/natsum-files/v1/natsum/runs'){
   let body='';for await(const chunk of req)body+=chunk
   const payload=JSON.parse(body)
   if(payload.op==='events'&&serverRun){
    facts.replays??=[];facts.replays.push({requestId:payload.requestId,after:payload.after})
    res.writeHead(200,{'Content-Type':'application/x-ndjson','Cache-Control':'no-store','X-Natsum-Run-Owner':'server','X-Natsum-Executor':'claude'})
    res.write('{"kind":"heartbeat"}\n');subscribers.add(res);res.on('close',()=>subscribers.delete(res));return
   }
  }
  if(pathname.startsWith('/natsum-files/')){
   const target=new URL(hostInfo.origin)
   const upstream=http.request(target.origin+pathname+url.search,{method:req.method,
    headers:{...req.headers,host:target.host,origin:target.origin}},response=>{
     res.writeHead(response.statusCode,response.headers)
     response.pipe(res)
    })
   upstream.on('error',()=>{if(!res.headersSent)res.writeHead(502);res.end()})
   res.on('close',()=>upstream.destroy())
   req.pipe(upstream)
   return
  }
  const base=name.startsWith('/assets/dumps/')?path.join(project,'frontend/dumps-host/public'):dist
  const relative=name.startsWith('/assets/dumps/')?name.slice('/assets/dumps'.length):name
  const file=path.resolve(base,'.'+relative)
  if(!file.startsWith(base+path.sep)){res.writeHead(403);res.end();return}
  try{let bytes=await fs.readFile(file);if(name.endsWith('.html')&&url.pathname.startsWith('/natsum/'))bytes=Buffer.from(bytes.toString().replaceAll('"/assets/','"/natsum/assets/').replace('</head>','<script>window.__NATSUM_POCKET__=true;window.__NATSUM_BASE_PATH__="/natsum/";</script></head>'));res.writeHead(200,{'Content-Type':mime[path.extname(file)]||'application/octet-stream','Cache-Control':'no-store'});res.end(bytes)}
  catch{res.writeHead(404);res.end()}
 })
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
 const origin='http://127.0.0.1:'+server.address().port
 let browser
 try{
  host=spawn(process.env.NATSUM_TEST_PYTHON||'python3',['-B','-u','-c',fixture],{cwd:project,stdio:['pipe','pipe','inherit']})
  hostExit=once(host,'exit')
  const lines=createInterface({input:host.stdout})
  const [first]=await Promise.race([once(lines,'line'),hostExit.then(()=>{throw Error('Isolated test host exited')})])
  hostInfo=JSON.parse(first)
  browser=await chromium.launch({executablePath:process.platform==='darwin'?path.join(__dirname,'chrome-mac-fixture.sh'):process.env.NATSUM_CHROME,headless:true,args:['--disable-background-networking','--no-proxy-server','--disable-crashpad-for-testing','--disable-breakpad']})
  const context=await browser.newContext({viewport:{width:1440,height:900},locale:'zh-CN',serviceWorkers:'block'})
  const page=await context.newPage()
  page.setDefaultTimeout(8000)
  page.on('pageerror',e=>facts.pageErrors.push(e.message))
  let modelsRead=0,modelCookie,chatCookie,questions=[],cookieProbe=false,manuallyDisabled=false,fixturePreset='standard',fixturePresetLocked=false
  let boundState={enabled:false,online:false,deviceName:'合成电脑',reason:'选择 DeekSuck 模型后连接'}
  await context.route('**/*',async route=>{
   const req=route.request(),url=new URL(req.url())
   if(url.origin!==origin){facts.external.push(url.origin);return route.abort()}
   const apiPath=url.pathname.replace(/^\/natsum(?=\/)/,'')
   if(!apiPath.startsWith('/natsum-files/'))return route.continue()
   if(url.pathname.startsWith('/natsum/')){assert.match(await req.headerValue('cookie')||'',/dsh-pocket-session=synthetic-fixture/);facts.prefixedRequests=(facts.prefixedRequests||0)+1}
   const payload=req.postDataJSON()||{},action=apiPath.split('/natsum/')[1]
   if(action==='gloom'&&!(payload.service==='runtime'&&payload.method!=='describe'))return route.continue()
   if(action?.startsWith('auth/')){facts.accountRequests++;return route.continue()}
   const cookie=await req.headerValue('cookie')||''
   const remote=/(?:^|; )natsum_deeksuck_session=([^;]+)/.exec(cookie)?.[1]
   let value
   if(url.pathname.endsWith('/workspace/info'))value={root:hostInfo.workspace,omlxEnabled:true,deeksuckEnabled:true,runsEnabled:!!serverRun,historyEnabled:!!serverRun,modesEnabled:true,executors}
   else if(url.pathname.endsWith('/files/readdir'))value=[]
   else if(action==='models'){
    modelsRead++
    if(remote)modelCookie=remote
    value={models:[{id:'fixture-model',name:'合成模型',provider:'oMLX',loaded:true,efforts:['high'],defaultEffort:'high'},...(remote?[{id:'fixture-model',name:'合成远程模型',provider:'DeekSuck',loaded:true,efforts:[],defaultEffort:null}]:[])]}
   }else if(action==='settings')value={revision:0,values:{}}
   else if(action==='modes')value={connected:true,locked:false,sessionId:payload.sessionId,revision:1,preset:fixturePreset,presetLocked:fixturePresetLocked,presetLockValue:fixturePresetLocked?fixturePreset:undefined,teamEnabled:true,teamAvailable:true,plan:{active:false,pending:false},goal:null,permissions:{currentValue:'read-only'}}
   else if(action==='gloom'&&payload.service==='runtime')value=payload.method==='describe'?{}:{pendingApprovals:[],pendingQuestions:questions,activeJobs:questions.length,historyRevision:serverHistoryRevision}
   else if(action==='question'){facts.answers=payload;questions=[];value={accepted:true}}
   else if(action==='remote'){
    if(payload.op==='disable'){manuallyDisabled=true;boundState={...boundState,enabled:false,online:false,reason:'远控已停用'}}
    if(payload.op==='enable'){manuallyDisabled=false;boundState={...boundState,enabled:true,online:true,owner:{id:42,username:'fixture-user'},reason:null}}
    if(payload.op==='selection'){
     facts.remoteSelections??=[];facts.remoteSelections.push(payload.provider)
     if(payload.provider==='DeekSuck'&&!manuallyDisabled&&remote)boundState={...boundState,enabled:true,online:true,owner:{id:42,username:'fixture-user'},reason:null}
     else if(payload.provider!=='DeekSuck')boundState={...boundState,enabled:false,online:false}
    }
    value=boundState
   }
   else if(action==='site')value={source:'local'}
   else if(action==='runs'){if(payload.op==='events')return route.continue();value={runs:serverRun&&payload.sessionId===serverRun.sessionId?[serverRun]:[],
    otherRunning:!serverRun||payload.sessionId===serverRun.sessionId?[]:[{sessionId:serverRun.sessionId,requestId:serverRun.requestId,title:serverRun.text,started:serverRun.started,state:serverRun.state}],
    pendingApprovals:[],pendingQuestions:[],historyRevision:serverHistoryRevision}}
   else if(action==='history'){
    if(payload.op==='append')facts.historyAppends=(facts.historyAppends||0)+1
    if(payload.op==='list'||(payload.op==='load'&&serverHistoryRevision>0))return route.continue()
    value=payload.op==='load'?{id:payload.sessionId,turns:[]}:{}
   }
   else if(action==='chat/cancel')facts.cancellations=(facts.cancellations||0)+1
   else if(action==='chat'){
    if(cookieProbe){chatCookie=remote;return route.fulfill({status:200,json:{value:{accepted:true}}})}
    facts.modelRequests++;return route.fulfill({status:500,json:{error:{message:'This test must not run a model'}}})
   }
   else value={}
   return route.fulfill({status:200,json:{value}})
  })
  await page.goto(origin,{waitUntil:'domcontentloaded'})
  const control=page.getByTestId('natsum-session-controls')
  await control.waitFor()
  // The directory owns both native changes and this window's local history invalidation.
  // Two separate windows and repeated disposal must never cross-notify or register a writer.
  const lifecycle=await page.evaluate(async()=>{
   const {createNatsumFullServiceProxy}=await import('/test-client.mjs')
   function open(){
    const local=new Set(),native=new Set()
    let calls=0,disposals=0
    const owner={onDidChange(fn){native.add(fn);return {dispose(){disposals++;native.delete(fn)}}},getCapabilities:async()=>({version:1})}
    const services=createNatsumFullServiceProxy({service:name=>{if(name==='windowProjectChanges')return owner;throw Error('Unexpected service '+name)}},
     {windowProjectDirectory:{projectService:{},remoteProjectService:{}}},fn=>{local.add(fn);return ()=>local.delete(fn)})
    const changes=services.windowProjectDirectory.changesService
    const subscription=changes.onDidChange(()=>{calls++})
    return {subscription,local,native,counts:()=>[calls,local.size,native.size,disposals]}
   }
   const first=open(),second=open()
   const invoke=source=>{for(const fn of source)fn()}
   invoke(first.local);invoke(second.native)
   const read=[first.counts(),second.counts()]
   const [late]=first.native
   first.subscription.dispose();first.subscription.dispose()
   late();invoke(first.local);invoke(first.native);invoke(second.local)
   second.subscription.dispose()
   return [read,first.counts(),second.counts()]
  })
  assert.deepEqual(lifecycle,[[[1,1,1,0],[1,1,1,0]],[1,0,0,1],[2,0,0,1]])
  facts.checks.push('directory notifications stay in their window and release both subscriptions exactly once')
  const select=async(name,id)=>{
   await page.getByTestId('natsum-executor').click()
   await page.getByRole('option',{name,exact:true}).click()
   await page.getByRole('listbox').waitFor({state:'hidden'})
   await page.waitForFunction(id=>document.querySelector('[data-testid=natsum-session-controls]')?.getAttribute('data-effective-executor')===id,id)
  }
  const checkModes=async(kernel,preset='standard')=>{
   const flags={...kernel.capabilities,...kernel.capabilities.presetCapabilities?.[preset]}
   const at=kernel.id+'/'+preset
   assert.equal(await page.locator('[data-natsum-dumps-slot=preset]').count(),flags.dumpsModes?1:0,at+' preset')
   const checks=['nativeTools','nativePlan','nativeCompaction','nativeSessionResume','nativeApprovals','runRecords']
   const enabled=await page.evaluate(async({kernel,preset,checks})=>{
    const {supportsKernelFeature}=await import('/test-client.mjs')
    return checks.map(name=>supportsKernelFeature(kernel,preset,name))
   },{kernel,preset,checks})
   assert.deepEqual(enabled,checks.map(name=>flags[name]===true),at+' native capability projection')
   await page.getByTestId('chat-attachment-button').first().click()
   await page.getByTestId('chat-attachment-menu-item').first().waitFor()
   for(const [feature,id] of [['planMode','chat-composer-session-action-plan'],['goals','prompt-suggestion-option-add-goal'],['workflow','chat-composer-session-action-workflow']])
    assert.equal(await page.getByTestId(id).isVisible(),flags[feature]===true,at+' '+feature)
   await page.keyboard.press('Escape')
   await page.getByTestId('prompt-suggestion-panel').waitFor({state:'hidden'})
  }
  for(const kernel of executors){
   await select(kernel.name,kernel.id)
   await checkModes(kernel)
   facts.checks.push(kernel.id+' native capabilities and composer actions')
   await page.screenshot({path:path.join(out,kernel.id+'.png')})
  }
  for(const preset of ['standard','ptc','minimal','cordis']){
   fixturePreset=preset
   await page.reload({waitUntil:'domcontentloaded'})
   await select('DSH','dsh')
   await checkModes(executors.find(k=>k.id==='dsh'),preset)
   if(preset==='minimal')await page.screenshot({path:path.join(out,'dsh-minimal.png')})
  }
  fixturePresetLocked=true
  await page.reload({waitUntil:'domcontentloaded'})
  await select('DSH','dsh')
  await page.locator('[data-testid=natsum-preset-control][data-locked=true]').waitFor()
  assert.equal(await page.locator('[data-testid=natsum-preset-control] [inert][aria-disabled=true]').count(),1)
  await page.screenshot({path:path.join(out,'dsh-locked.png')})
  facts.checks.push('DSH four native presets apply exact per-preset capabilities; persisted native preset lock disables changing it')
  fixturePreset='standard';fixturePresetLocked=false
  await select('自动路由',null)
  assert.equal(await page.locator('[data-natsum-dumps-slot=preset]').count(),0)
  facts.checks.push('auto does not expose DSH presets')
  const signIn=page.getByTestId('natsum-account-sign-in')
  const accountMenu=page.getByTestId('login-trigger')
  const logOut=page.getByTestId('natsum-account-logout')
  const sessionCookie=async()=> (await context.cookies(origin)).find(cookie=>cookie.name==='natsum_deeksuck_session')
  await signIn.click()
  const initialReads=modelsRead
  await page.locator('#natsum-deeksuck-username').fill('fixture-user')
  const fixtureValue='synthetic-password'
  await page.locator('#natsum-deeksuck-password').fill(fixtureValue)
  const login=page.waitForResponse(r=>r.url().endsWith('/auth/login'))
  await page.getByTestId('natsum-deeksuck-login-submit').click()
  const response=await login
  assert.ok(response.ok())
  assert.deepEqual(response.request().postDataJSON(),{username:'fixture-user',password:fixtureValue})
  await logOut.waitFor()
  await page.keyboard.press('Escape')
  const cookie=await sessionCookie()
  assert.ok(cookie?.httpOnly && cookie.value && cookie.value!=='synthetic-site-token')
  assert.equal(await page.evaluate(()=>document.cookie.includes('natsum_deeksuck_session')),false)
  await page.reload({waitUntil:'domcontentloaded'})
  await accountMenu.getByText('fixture-user',{exact:true}).waitFor()
  await accountMenu.getByText('F',{exact:true}).waitFor()
  assert.equal(await signIn.count(),0)
  await page.getByTestId('chat-model-select-trigger').filter({hasText:'合成模型'}).waitFor()
  assert.ok(modelsRead>initialReads,'restoring account refreshes model catalog')
  cookieProbe=true
  assert.equal(await page.evaluate(async()=>{
   const client=await import('/test-client.mjs')
   return (await client.requestLocal('chat',{provider:'DeekSuck',model:'fixture-model',synthetic:true})).status
  }),200)
  cookieProbe=false
  facts.desktopAccountCookie=modelCookie===cookie.value
  facts.chatAccountCookie=chatCookie===cookie.value
  assert.equal(facts.desktopAccountCookie,true);assert.equal(facts.chatAccountCookie,true)
  facts.checks.push('desktop HttpOnly account cookie reaches models and chat through the real request helper')
  await page.keyboard.press('Escape')
  await page.getByTestId('chat-model-select-trigger').click()
  await page.getByTestId('composer-provider-trigger').click()
  await page.getByRole('option',{name:'DeekSuck',exact:true}).click()
  await page.getByTestId('composer-provider-panel').waitFor({state:'hidden'})
  await page.getByTestId('composer-model-panel').getByRole('option').filter({hasText:'合成远程模型'}).first().click()
  if(await page.getByTestId('composer-model-panel').isVisible())await page.getByTestId('composer-model-panel').press('Escape')
  await page.getByTestId('composer-model-panel').waitFor({state:'hidden'})
  await page.getByTestId('chat-model-select-trigger').filter({hasText:'合成远程模型'}).waitFor()
  assert.equal(await page.locator('[data-testid="composer-thought-meter"]:not([data-progress="0"])').count(),0,'previous effort was cleared')
  assert.equal(await page.getByTestId('v4-composer-input').isVisible(),true)
  facts.checks.push('switch to a loaded model without reasoning levels keeps the native composer usable')
  await page.getByTestId('login-trigger').click();await page.getByTestId('natsum-account-open').click()
  const remotePanel=page.getByTestId('natsum-remote-status')
  await remotePanel.getByText('在线',{exact:true}).waitFor()
  await remotePanel.filter({hasText:'Pocket'}).filter({hasText:'合成电脑'}).waitFor()
  await page.getByRole('dialog').getByText('fixture-user',{exact:true}).waitFor()
  assert.equal(boundState.owner.username,'fixture-user')
  await page.getByTestId('natsum-remote-toggle').click()
  await remotePanel.getByText('已停用',{exact:true}).waitFor()
  await page.evaluate(async()=>{const client=await import('/test-client.mjs');await client.requestLocal('remote',{op:'selection',provider:'DeekSuck',model:'fixture-model'})})
  assert.equal(boundState.enabled,false,'selection does not override a manual remote disable')
  await page.getByTestId('natsum-remote-toggle').click()
  await remotePanel.getByText('在线',{exact:true}).waitFor()
  await page.screenshot({path:path.join(out,'account-remote.png')})
  await page.keyboard.press('Escape')
  await page.getByTestId('chat-model-select-trigger').click()
  await page.getByTestId('composer-provider-trigger').click()
  await page.getByRole('option',{name:'oMLX',exact:true}).click()
  await page.getByTestId('composer-provider-panel').waitFor({state:'hidden'})
  await page.getByTestId('composer-model-panel').getByRole('option').filter({hasText:'合成模型'}).first().click()
  if(await page.getByTestId('composer-model-panel').isVisible())await page.getByTestId('composer-model-panel').press('Escape')
  await page.getByTestId('composer-model-panel').waitFor({state:'hidden'})
  await page.getByTestId('login-trigger').click();await page.getByTestId('natsum-account-open').click()
  await remotePanel.getByText('已停用',{exact:true}).waitFor()
  assert.ok(facts.remoteSelections.includes('DeekSuck'))
  assert.equal(facts.remoteSelections.at(-1),'oMLX')
  facts.checks.push('account remote status, owner/device, manual disable/enable and provider selection lifecycle')
  const loggedInReads=modelsRead
  const logout=page.waitForResponse(r=>r.url().endsWith('/auth/logout'))
  await logOut.click()
  const logoutResponse=await logout
  assert.ok(logoutResponse.ok())
  assert.deepEqual((await logoutResponse.json()).value,{success:true})
  await signIn.waitFor()
  assert.equal(await sessionCookie(),undefined)
  assert.ok(modelsRead>loggedInReads,'logout refreshes model catalog')
  facts.checks.push('account restore and logout refresh model catalog')
  facts.modelsRead=modelsRead
  await page.screenshot({path:path.join(out,'account.png')})
  await page.context().addCookies([{name:'dsh-pocket-session',value:'synthetic-fixture',url:origin}])
  await page.setViewportSize({width:390,height:844})
  for(const theme of ['gloom-light','gloom-dark']){
   await page.evaluate(theme=>localStorage.setItem('gloom-theme',theme),theme)
   await page.goto(origin+'/natsum/',{waitUntil:'domcontentloaded'})
   await control.waitFor()
   await page.locator('[data-mobile-page=chat]').waitFor()
   assert.equal(await page.evaluate(()=>window.__NATSUM_POCKET__),true)
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth),false)
   const bounds=await control.boundingBox()
   assert.ok(bounds.x>=0&&bounds.x+bounds.width<=391,'mobile composer controls fit the viewport')
   await page.getByTestId('natsum-executor').click()
   await page.getByRole('option',{name:'Pi',exact:true}).click()
   assert.equal(await page.locator('[data-natsum-dumps-slot=preset]').count(),0)
   await page.screenshot({path:path.join(out,'pocket-'+theme+'.png')})
   facts.checks.push('390px Pocket '+theme+' with prefixed API and paired cookie')
  }
  assert.ok(facts.prefixedRequests>0)
  questions=[{requestId:'fixture-request',id:'native-question',questions:[
   {id:'permission',question:'选择权限',allowFreeText:false,options:[{id:'allow_once',label:'允许一次'},{id:'allow_always',label:'始终允许'},{id:'reject_once',label:'拒绝'}]},
   {id:'targets',question:'选择项目',multiple:true,allowFreeText:false,options:[{id:'code',label:'代码'},{id:'docs',label:'文档'}]},
   {id:'note',question:'备注',allowFreeText:true},
  ]}]
  await page.reload({waitUntil:'domcontentloaded'})
  const question=page.locator('[data-elicitation-dialog-card]:visible').first()
  const footer=question.locator('[data-elicitation-dialog-footer] button')
  await question.getByText('选择权限',{exact:true}).waitFor()
  assert.equal(await question.getByRole('option',{selected:true}).count(),0)
  assert.equal(facts.answers,undefined)
  await question.getByRole('option',{name:/始终允许/}).click()
  await question.getByText('选择项目',{exact:true}).waitFor()
  await question.getByRole('checkbox',{name:/代码/}).click()
  await question.getByRole('checkbox',{name:/文档/}).click()
  await footer.last().click()
  await question.getByText('备注',{exact:true}).waitFor()
  await question.locator('textarea').fill('合成回答')
  await page.screenshot({path:path.join(out,'pocket-question.png')})
  await footer.last().click()
  await question.waitFor({state:'hidden'})
  assert.deepEqual(facts.answers,{requestId:'fixture-request',id:'native-question',answers:{permission:'allow_always',targets:['code','docs'],note:'合成回答'}})
  facts.checks.push('native questions preserve permission ids, multiple selections and free text')
  questions=[{requestId:'plan-request',id:'plan-question',questions:[
    {id:'decision',question:'是否批准合成计划',allowFreeText:false,intent:{kind:'plan-review',approve:'approve'},
     options:[{id:'approve',label:'按计划执行'},{id:'reject',label:'拒绝计划'}]},
  ]}]
  await page.reload({waitUntil:'domcontentloaded'})
  await question.waitFor()
  assert.equal(await footer.last().isDisabled(),true,'plan approval requires an explicit choice')
  await question.getByRole('option').last().click()
  await question.waitFor({state:'hidden'})
  assert.deepEqual(facts.answers,{requestId:'plan-request',id:'plan-question',answers:{decision:'reject'}})
  facts.checks.push('plan approval has no default choice and preserves the explicit rejection')
  serverRun={id:'shared-run',requestId:'shared-run',sessionId:'shared-session',model:'fixture-model',provider:'oMLX',effort:'high',executor:'claude',requestedExecutor:'claude',text:'合成共享任务',answer:'共享',reasoning:'',state:'running',started:Date.now(),sequence:2,tools:[]}
  const desktop=await context.newPage()
  desktop.setDefaultTimeout(8000)
  await desktop.setViewportSize({width:1440,height:900})
  desktop.on('pageerror',e=>facts.pageErrors.push(e.message))
  await Promise.all([page.reload({waitUntil:'domcontentloaded'}),desktop.goto(origin,{waitUntil:'domcontentloaded'})])
  await Promise.all([page.getByText('共享',{exact:true}).first().waitFor(),desktop.getByText('共享',{exact:true}).first().waitFor()])
  let deadline=Date.now()+6000;while(subscribers.size<2&&Date.now()<deadline)await page.waitForTimeout(25)
  assert.ok(subscribers.size>=2,'both browser subscriptions attach')
  serverRun.answer='共享答案';serverRun.sequence=3
  for(const res of subscribers)res.write(JSON.stringify({kind:'text',text:'答案',seq:3,sequence:3})+'\n')
  await Promise.all([page.getByText('共享答案',{exact:true}).first().waitFor(),desktop.getByText('共享答案',{exact:true}).first().waitFor()])
  await desktop.reload({waitUntil:'domcontentloaded'})
  await desktop.getByText('共享答案',{exact:true}).first().waitFor()
  deadline=Date.now()+6000;while(subscribers.size<2&&Date.now()<deadline)await page.waitForTimeout(25)
  assert.ok(subscribers.size>=2,'reloaded browser attaches to the same run')
  assert.equal(facts.cancellations||0,0,'detaching a browser must not cancel the shared run')
  assert.ok(facts.replays.some(row=>row.after===3),'new browser resumes after the snapshot sequence')
  serverRun.state='completedSuccess';serverRun.ended=Date.now();serverRun.sequence=5;serverRun.backgroundActive=true;serverRun.backgroundTasks=1
  serverRun.tools=[{id:'background-service',name:'exec_command',input:{cmd:'echo synthetic-running'},summary:'合成后台服务',state:'running',started:Date.now()}]
  for(const res of subscribers){res.write(JSON.stringify({kind:'run_end',turn:serverRun,seq:4,sequence:4})+'\n');res.end('{"kind":"done","seq":5,"sequence":5}\n')}
  const clients=[page,desktop]
  const tool=(client,status)=>client.locator('[data-tool-call-id="background-service"][data-tool-name="Bash"][data-status="'+status+'"]')
  await Promise.all(clients.map(async client=>{
   const group=client.getByTestId('chat-assistant-history-trigger-shared-run')
   await group.waitFor()
   if(await group.getAttribute('aria-expanded')!=='true')await group.click()
   await tool(client,'in_progress').filter({hasText:'echo synthetic-running'}).waitFor()
   assert.equal(await client.locator('[data-tool-call-id]:visible').count(),1)
  }))
  serverRun.sequence=6;serverRun.backgroundActive=false;serverRun.backgroundTasks=0;serverRun.tools[0]={...serverRun.tools[0],state:'succeeded',ended:Date.now(),result:'合成后台已完成'}
  await Promise.all(clients.map(async client=>{
   await tool(client,'completed').filter({hasText:'echo synthetic-running'}).waitFor()
   assert.equal(await tool(client,'in_progress').count(),0)
   assert.equal(await client.locator('[data-tool-call-id]:visible').count(),1)
  }))
  facts.checks.push('settled server-owned run keeps running native tools and merges later background completion by snapshot sequence')
  serverTitle='合成九B会话标题'
  const committed=Promise.race([once(lines,'line'),hostExit.then(()=>{throw Error('History fixture exited')})])
  host.stdin.write(JSON.stringify({title:serverTitle,turn:serverRun})+'\n')
  const [receipt]=await committed
  assert.equal(JSON.parse(receipt).sessions[0].title,serverTitle)
  serverHistoryRevision++
  await desktop.getByTestId('conversation-section').getByTestId('task-item-shared-session').filter({hasText:serverTitle}).waitFor()
  facts.checks.push('historyRevision refreshes the committed 9B title in the existing conversation list')
  assert.equal(facts.historyAppends||0,0,'server-owned runs must not append duplicate browser history')
  facts.checks.push('two browsers observe one server-owned run; reload resumes by sequence without cancellation or duplicate history')
  assert.equal(await page.getByText('无法读取本机历史记录',{exact:true}).count(),0)
  await page.screenshot({path:path.join(out,'pocket-shared-run.png')})
  await desktop.close()
  assert.deepEqual(facts.pageErrors,[])
  assert.equal(facts.external.length,0)
  assert.equal(facts.modelRequests,0)
  facts.ok=true
 }finally{
  if(browser)await browser.close()
  for(const res of subscribers)res.destroy()
  server.closeAllConnections()
  await new Promise(resolve=>server.close(resolve))
  if(host){host.stdin.end();const [code]=await hostExit;assert.equal(code,0,'isolated API shut down cleanly')}
  await fs.writeFile(path.join(out,'result.json'),JSON.stringify(facts,null,2)+'\n')
 }
}
main().then(()=>process.stdout.write(JSON.stringify(facts,null,2)+'\n')).catch(e=>{console.error(e);process.exitCode=1})
