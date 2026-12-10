// Browser acceptance against the built source entry and synthetic API replies. No model or account is contacted.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core')
const fs=require('node:fs/promises'),path=require('node:path'),http=require('node:http'),assert=require('node:assert/strict')
const project=path.resolve(__dirname,'..'),out=path.join(project,'reports/kernel-ui-browser')
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.json':'application/json','.woff2':'font/woff2'}
const facts={checks:[],pageErrors:[],external:[],modelRequests:0,accountRequests:0}
async function main(){
 await fs.mkdir(out,{recursive:true})
 const clientModule=await require('../frontend/gloom-app/node_modules/esbuild').build({entryPoints:[path.join(project,'frontend/gloom-app/packages/web/src/natsum-chat.ts')],bundle:true,platform:'browser',format:'esm',write:false})
 let serverRun,serverHistoryRevision=0,serverTitle=''
 const subscribers=new Set()
 const executors=await Promise.all(['pi','dsh','claude'].map(async id=>({id,name:{pi:'Pi',dsh:'DSH',claude:'Claude'}[id],ready:true,capabilities:JSON.parse(await fs.readFile(path.join(project,'backend/natsum-'+id+'/capabilities.json'),'utf8'))})))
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
  const base=name.startsWith('/assets/dumps/')?path.join(project,'frontend/dumps-host/public'):path.join(project,'frontend/gloom-app/natsum-web-dist')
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
  browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']})
  const context=await browser.newContext({viewport:{width:1440,height:900},locale:'zh-CN',serviceWorkers:'block'})
  const page=await context.newPage()
  page.setDefaultTimeout(10000)
  page.on('pageerror',e=>facts.pageErrors.push(e.message))
  let remote=false,modelsRead=0,questions=[],cookieProbe=false,manuallyDisabled=false,fixturePreset='standard',fixturePresetLocked=false
  let boundState={enabled:false,online:false,deviceName:'合成电脑',reason:'选择 DeekSuck 模型后连接'}
  await page.route('**/*',async route=>{
   const req=route.request(),url=new URL(req.url())
   if(url.origin!==origin){facts.external.push(url.origin);return route.abort()}
   const apiPath=url.pathname.replace(/^\/natsum(?=\/)/,'')
   if(!apiPath.startsWith('/natsum-files/'))return route.continue()
   if(url.pathname.startsWith('/natsum/')){assert.match(req.headers().cookie||'',/dsh-pocket-session=synthetic-fixture/);facts.prefixedRequests=(facts.prefixedRequests||0)+1}
   const payload=req.postDataJSON()||{},action=apiPath.split('/natsum/')[1]
   let value
   if(url.pathname.endsWith('/workspace/info'))value={root:'/synthetic/natsum-kernel-ui',omlxEnabled:true,deeksuckEnabled:true,runsEnabled:!!serverRun,historyEnabled:!!serverRun,modesEnabled:true,executors}
   else if(url.pathname.endsWith('/files/readdir'))value=[]
   else if(action==='models'){
    modelsRead++
    if(remote && /natsum_deeksuck_session=fixture-account/.test(req.headers().cookie||''))facts.desktopAccountCookie=true
    value={models:[{id:'fixture-model',name:'合成模型',provider:'oMLX',loaded:true,efforts:['high'],defaultEffort:'high'},...(remote?[{id:'fixture-model',name:'合成远程模型',provider:'DeekSuck',loaded:true,efforts:[],defaultEffort:null}]:[])]}
   }else if(action==='settings')value={revision:0,values:{}}
   else if(action==='modes')value={connected:true,locked:false,sessionId:payload.sessionId,revision:1,preset:fixturePreset,presetLocked:fixturePresetLocked,presetLockValue:fixturePresetLocked?fixturePreset:undefined,teamEnabled:true,teamAvailable:true,plan:{active:false,pending:false},goal:null,permissions:{currentValue:'read-only'}}
   else if(action==='gloom'&&payload.service==='runtime')value=payload.method==='describe'?{}:{pendingApprovals:[],pendingQuestions:questions,activeJobs:questions.length,historyRevision:0}
   else if(action==='gloom'&&payload.service==='tasks'&&payload.method==='listTaskMetas')value=[]
   else if(action==='question'){facts.answers=payload;questions=[];value={accepted:true}}
   else if(action==='remote'){
    if(payload.op==='disable'){manuallyDisabled=true;boundState={...boundState,enabled:false,online:false,reason:'远控已停用'}}
    if(payload.op==='enable'){manuallyDisabled=false;boundState={...boundState,enabled:true,online:true,owner:{id:7,username:'合成账号'},reason:null}}
    if(payload.op==='selection'){
     facts.remoteSelections??=[];facts.remoteSelections.push(payload.provider)
     if(payload.provider==='DeekSuck'&&!manuallyDisabled&&remote)boundState={...boundState,enabled:true,online:true,owner:{id:7,username:'合成账号'},reason:null}
     else if(payload.provider!=='DeekSuck')boundState={...boundState,enabled:false,online:false}
    }
    value=boundState
   }
   else if(action==='site')value={source:'local'}
   else if(action==='auth/session'){facts.accountRequests++;value={authenticated:remote,user:remote?{username:'合成账号'}:undefined};if(remote)return route.fulfill({status:200,json:{value},headers:{'Set-Cookie':'natsum_deeksuck_session=fixture-account; Path=/; HttpOnly; SameSite=Lax'}})}
   else if(action==='auth/logout'){facts.accountRequests++;remote=false;value={authenticated:false}}
   else if(action==='runs'){if(payload.op==='events')return route.continue();value={runs:serverRun?[serverRun]:[],pendingApprovals:[],pendingQuestions:[],historyRevision:0}}
   else if(action==='history'){if(payload.op==='append')facts.historyAppends=(facts.historyAppends||0)+1;value=payload.op==='list'?{sessions:[]}:payload.op==='load'?{id:payload.sessionId,turns:[]}:{} }
   else if(action==='chat'){
    if(cookieProbe){assert.match(req.headers().cookie||'',/natsum_deeksuck_session=fixture-account/);facts.chatAccountCookie=true;return route.fulfill({status:200,json:{value:{accepted:true}}})}
    facts.modelRequests++;return route.fulfill({status:500,json:{error:{message:'This test must not run a model'}}})
   }
   else value={}
   return route.fulfill({status:200,json:{value}})
  })
  await page.goto(origin,{waitUntil:'domcontentloaded'})
  const control=page.getByTestId('natsum-session-controls')
  await control.waitFor()
  for(const kernel of executors){
   await page.getByTestId('natsum-executor').click()
   await page.getByRole('option',{name:kernel.name,exact:true}).click()
   await page.waitForFunction(id=>document.querySelector('[data-testid=natsum-session-controls]')?.getAttribute('data-effective-executor')===id,kernel.id)
   assert.equal(await page.locator('[data-natsum-dumps-slot=preset]').count(),kernel.capabilities.dumpsModes?1:0,kernel.id+' preset')
   await page.getByRole('button',{name:'会话模式',exact:true}).click()
   for(const [feature,label] of [['planMode','计划模式'],['goals','设定会话目标'],['workflow','工作流'],['runRecords','运行记录']]){
    const visible=await page.getByRole('menuitem',{name:label,exact:true}).isVisible().catch(()=>false)
    assert.equal(visible,kernel.capabilities[feature]===true,kernel.id+' '+feature)
   }
   await page.keyboard.press('Escape')
   const native=await page.getByTestId('natsum-native-capabilities').allTextContents()
   for(const [feature,label] of [['nativeTools','内置工具'],['nativePlan','原生计划'],['nativeCompaction','原生压缩'],['nativeSessionResume','会话续接'],['nativeApprovals','原生审批']])assert.equal(native.join('').includes(label),kernel.capabilities[feature]===true,kernel.id+' '+feature)
   facts.checks.push(kernel.id+' capabilities and dedicated presets')
   await page.screenshot({path:path.join(out,kernel.id+'.png')})
  }
  for(const preset of ['standard','ptc','minimal','cordis']){
   fixturePreset=preset
   await page.reload({waitUntil:'domcontentloaded'})
   await page.getByTestId('natsum-executor').click();await page.getByRole('option',{name:'DSH',exact:true}).click()
   const capabilities=executors.find(kernel=>kernel.id==='dsh').capabilities.presetCapabilities[preset]
   await page.getByRole('button',{name:'会话模式',exact:true}).click()
   for(const [feature,label] of [['planMode','计划模式'],['goals','设定会话目标'],['workflow','工作流']])assert.equal(await page.getByRole('menuitem',{name:label,exact:true}).isVisible().catch(()=>false),capabilities[feature]===true,preset+' '+feature)
   await page.keyboard.press('Escape')
   const badges=(await page.getByTestId('natsum-native-capabilities').allTextContents()).join('')
   assert.equal(badges.includes('原生计划'),capabilities.planMode===true,preset+' native plan badge')
   if(preset==='minimal')await page.screenshot({path:path.join(out,'dsh-minimal.png')})
  }
  fixturePresetLocked=true
  await page.reload({waitUntil:'domcontentloaded'})
  await page.getByTestId('natsum-executor').click();await page.getByRole('option',{name:'DSH',exact:true}).click()
  await page.locator('[data-testid=natsum-preset-control][data-locked=true]').waitFor()
  assert.equal(await page.locator('[data-testid=natsum-preset-control] [inert]').count(),1)
  await page.getByText('预设已绑定 · 新建会话可切换',{exact:true}).waitFor()
  await page.screenshot({path:path.join(out,'dsh-locked.png')})
  facts.checks.push('DSH four native presets apply exact per-preset capabilities; persisted native preset lock disables changing it')
  fixturePreset='standard';fixturePresetLocked=false
  await page.getByTestId('natsum-executor').click()
  await page.getByRole('option',{name:'自动路由',exact:true}).click()
  assert.equal(await page.locator('[data-natsum-dumps-slot=preset]').count(),0)
  facts.checks.push('auto does not expose DSH presets')
  await page.getByRole('button',{name:'本机工作区',exact:true}).click()
  await page.getByTestId('natsum-account-open').click()
  await page.getByRole('dialog').filter({hasText:'DeekSuck 账号'}).waitFor()
  const initialReads=modelsRead
  remote=true
  await page.getByRole('button',{name:'关联 Deeksuck 已登录的账号',exact:true}).click()
  await page.getByText('合成账号 · 退出也会结束关联的 DeekSuck 网站会话。',{exact:true}).waitFor()
  await page.waitForFunction(()=>document.body.textContent.includes('退出 DeekSuck'))
  assert.ok(modelsRead>initialReads,'restoring account refreshes model catalog')
  cookieProbe=true
  assert.equal(await page.evaluate(async()=>{
   const client=await import('/test-client.mjs')
   return (await client.requestLocal('chat',{provider:'DeekSuck',model:'fixture-model',synthetic:true})).status
  }),200)
  cookieProbe=false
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
  await page.getByTestId('login-trigger').click();await page.getByTestId('natsum-account-open').click()
  const remotePanel=page.getByTestId('natsum-remote-status')
  await remotePanel.getByText('在线',{exact:true}).waitFor()
  await remotePanel.getByText('合成电脑',{exact:true}).waitFor()
  await remotePanel.getByText('合成账号',{exact:true}).waitFor()
  await page.getByTestId('natsum-remote-toggle').click()
  await remotePanel.getByText('远控已停用',{exact:true}).waitFor()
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
  await remotePanel.getByText('未连接',{exact:true}).waitFor()
  assert.ok(facts.remoteSelections.includes('DeekSuck'))
  assert.equal(facts.remoteSelections.at(-1),'oMLX')
  facts.checks.push('account remote status, owner/device, manual disable/enable and provider selection lifecycle')
  const loggedInReads=modelsRead
  await page.getByRole('button',{name:'退出 DeekSuck',exact:true}).click()
  await page.getByRole('button',{name:'关联 Deeksuck 已登录的账号',exact:true}).waitFor()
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
  const question=page.getByTestId('natsum-question')
  await question.waitFor()
  assert.equal(await question.getByRole('button',{name:'提交回答',exact:true}).isDisabled(),true)
  await question.locator('input[value=allow_always]').check()
  await question.locator('input[value=code]').check()
  await question.locator('input[value=docs]').check()
  await question.getByRole('textbox',{name:'备注 · 补充回答'}).fill('合成回答')
  await page.screenshot({path:path.join(out,'pocket-question.png')})
  await question.getByRole('button',{name:'提交回答',exact:true}).click()
  await question.waitFor({state:'hidden'})
  assert.deepEqual(facts.answers,{requestId:'fixture-request',id:'native-question',answers:{permission:'allow_always',targets:['code','docs'],note:'合成回答'}})
  facts.checks.push('native questions preserve permission ids, multiple selections and free text')
  serverRun={id:'shared-run',requestId:'shared-run',sessionId:'shared-session',model:'fixture-model',provider:'oMLX',effort:'high',executor:'claude',requestedExecutor:'claude',text:'合成共享任务',answer:'共享',reasoning:'',state:'running',started:Date.now(),sequence:2,tools:[]}
  await page.context().unroute('**/*')
  // Reuse the same synthetic API implementation for an independent desktop browser page.
  const intercept=async route=>{
   const req=route.request(),url=new URL(req.url()),apiPath=url.pathname.replace(/^\/natsum(?=\/)/,'')
   if(url.origin!==origin)return route.abort()
   if(!apiPath.startsWith('/natsum-files/'))return route.continue()
   const payload=req.postDataJSON()||{},action=apiPath.split('/natsum/')[1]
   let value={}
   if(apiPath.endsWith('/workspace/info'))value={root:'/synthetic/natsum-kernel-ui',omlxEnabled:true,runsEnabled:true,historyEnabled:true,modesEnabled:true,executors}
   else if(apiPath.endsWith('/files/readdir'))value=[]
   else if(action==='models')value={models:[{id:'fixture-model',name:'合成模型',provider:'oMLX',loaded:true,efforts:['high'],defaultEffort:'high'}]}
   else if(action==='settings')value={revision:0,values:{}}
   else if(action==='modes')value={connected:true,locked:false,sessionId:payload.sessionId,revision:1,preset:'standard',teamEnabled:false,teamAvailable:false,plan:{active:false,pending:false},goal:null,permissions:{currentValue:'read-only'}}
   else if(action==='gloom'&&payload.service==='runtime')value=payload.method==='describe'?{}:{pendingApprovals:[],pendingQuestions:[],activeJobs:1,historyRevision:0}
   else if(action==='gloom'&&payload.service==='tasks'&&payload.method==='listTaskMetas')value=[]
   else if(action==='runs'){if(payload.op==='events')return route.continue();value={runs:[serverRun],pendingApprovals:[],pendingQuestions:[],historyRevision:serverHistoryRevision}}
   else if(action==='history'){if(payload.op==='append')facts.historyAppends=(facts.historyAppends||0)+1;value=payload.op==='list'?{sessions:serverTitle?[{id:serverRun.sessionId,title:serverTitle,createdAt:serverRun.started,updatedAt:serverRun.ended,turnCount:1}]:[]}:payload.op==='load'?{id:payload.sessionId,turns:[]}:{} }
   else if(action==='chat/cancel')facts.cancellations=(facts.cancellations||0)+1
   else if(action==='chat')facts.modelRequests++
   return route.fulfill({status:200,json:{value}})
  }
  await page.unroute('**/*')
  await page.context().route('**/*',intercept)
  const desktop=await page.context().newPage();await desktop.setViewportSize({width:1440,height:900})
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
  serverRun.tools=[{id:'background-service',name:'exec_command',summary:'合成后台服务',state:'running',started:Date.now()}]
  for(const res of subscribers){res.write(JSON.stringify({kind:'run_end',turn:serverRun,seq:4,sequence:4})+'\n');res.end('{"kind":"done","seq":5,"sequence":5}\n')}
  await page.waitForTimeout(250)
  await Promise.all([page.getByTestId('natsum-tool-activity').filter({hasText:'1 项执行中'}).waitFor(),desktop.getByTestId('natsum-tool-activity').filter({hasText:'1 项执行中'}).waitFor()])
  serverRun.sequence=6;serverRun.backgroundActive=false;serverRun.backgroundTasks=0;serverRun.tools[0]={...serverRun.tools[0],state:'succeeded',ended:Date.now(),result:'合成后台已完成'}
  await Promise.all([page.getByTestId('natsum-tool-activity').filter({hasText:'1 项操作'}).waitFor(),desktop.getByTestId('natsum-tool-activity').filter({hasText:'1 项操作'}).waitFor()])
  facts.checks.push('settled server-owned run keeps running native tools and merges later background completion by snapshot sequence')
  serverTitle='合成九B会话标题';serverHistoryRevision++
  await desktop.getByText(serverTitle,{exact:true}).first().waitFor()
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
  await fs.writeFile(path.join(out,'result.json'),JSON.stringify(facts,null,2)+'\n')
 }
}
main().then(()=>process.stdout.write(JSON.stringify(facts,null,2)+'\n')).catch(e=>{console.error(e);process.exitCode=1})
