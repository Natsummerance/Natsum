// Opt-in deployed Pocket proof. Credentials enter over stdin only. Never capture
// the real sidebar, user conversations, cookies, model configuration or bodies.
'use strict'
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core')
const {randomUUID,randomInt}=require('node:crypto')
const fs=require('node:fs/promises')
const os=require('node:os'),path=require('node:path')
const site='https://ai.iphone5.cn', root='http://127.0.0.1:5279'
let phase='preflight'
function verify(value,label){ if(!value)throw Object.assign(Error(label),{safe:label}) }
async function main(){
 verify(process.env.NATSUM_PUBLIC_POCKET_PROOF==='1','explicit opt in required')
 const creds=JSON.parse(require('node:fs').readFileSync(0,'utf8'))
 const browser=await chromium.launch({executablePath:process.platform==='darwin'?path.join(__dirname,'chrome-mac-fixture.sh'):process.env.NATSUM_CHROME,headless:true})
 const ctx=await browser.newContext({isMobile:true,hasTouch:true,viewport:{width:390,height:844},serviceWorkers:'block'})
 await ctx.route('**/*',r=>new URL(r.request().url()).origin===site?r.continue():r.abort())
 const page=await ctx.newPage()
 const results=[]
 const pass=event=>{console.log('pass',event);results.push(event)}
 let csrf,dir,project,login=false,cleanup=true
 const ownProofs=[]
 function proof(executor){
  const test={sid:randomUUID(),rid:randomUUID(),executor}
  ownProofs.push(test)
  return test
 }
 const headers=workspace=>({'Content-Type':'application/json','X-Natsum-Intent':'1',...(workspace?{'X-Natsum-Workspace':encodeURIComponent(workspace)}:{})})
 async function local(route,payload,scope){
  const response=await fetch(root+'/natsum-files/v1/'+route,{method:'POST',headers:{Origin:root,...headers(scope)},body:JSON.stringify(payload),signal:AbortSignal.timeout(35000)})
  verify(response.ok,'desktop '+route+' '+response.status)
  return (await response.json()).value
 }
 async function remote(route,payload,scope){
  verify(new URL(page.url()).origin===site,'public origin')
  const reply=await page.evaluate(async({route,payload,headers})=>{
   const r=await fetch('/natsum/natsum-files/v1/'+route,{method:'POST',redirect:'error',headers,body:JSON.stringify(payload),signal:AbortSignal.timeout(95000)})
   if(!r.ok)return {status:r.status}
   if(route!=='natsum/chat')return {status:r.status,data:(await r.json()).value}
   const header=name=>r.headers.get('X-Natsum-'+name)
   const received={executor:header('Executor'),permission:header('Permission'),active:header('Plan-Active'),
    revision:header('Mode-Revision'),native:decodeURIComponent(header('Native-Mode')||'')}
   const frames=(await r.text()).trim().split('\n').map(line=>JSON.parse(line))
   const ended=frames.find(f=>f.kind==='run_end')?.turn
   return {status:r.status,data:{received,success:ended?.state==='completedSuccess',read:frames.some(f=>f.kind==='tool'&&f.state==='succeeded'&&f.name?.toLowerCase()==='read'),output:ended?.answer,id:ended?.id}}
  },{route,payload,headers:headers(scope)})
  verify(reply.status===200,'remote '+route+' '+(payload.method||payload.op||'')+' '+reply.status)
  return reply.data
 }
 function verifyReceipt(reply,turn,mode) {
  const {executor,permission,active,revision,native}=reply.received
  verify(executor===turn.executor,'public executor header')
  verify(permission==='read-only'&&permission===turn.permission,'public permission header')
  verify(active===String(turn.planActive)&&active==='false','public plan header')
  verify(revision===String(mode.revision)&&revision===String(turn.modeRevision),'public revision header')
  verify(native&&native===turn.nativeMode,'public native mode header')
  pass('public mode headers match Mac turn')
 }
 const projectOp=(method,...args)=>remote('natsum/gloom',{service:'project',method,args})
 async function questionThroughMobile(model) {
  const {sid,rid}=proof('zcode')
  phase='public question mode'
  const mode=await remote('natsum/modes',{op:'permission',sessionId:sid,value:'read-only'},dir)
  const prompt='请务必调用一次 AskUserQuestion 原生提问工具，只问一道单选题“选择哪一个？”，选项为 ChoiceA（第一项）和 ChoiceB（第二项）。收到结果后只回复实际选择的英文标签。不要调用其他工具，禁止读写文件、执行命令或联网。'
  const watch={op:'snapshot',watch:true,sessionId:sid,requestId:rid}
  const snapshot=()=>local('natsum/runs',watch,dir)
  const mobile=await ctx.newPage()
  phase='public question request'
  const complete=remote('natsum/chat',{sessionId:sid,requestId:rid,executor:'zcode',task:'chat',
   modeRevision:mode.revision,provider:model.provider,model:model.id,effort:model.defaultEffort,
   messages:[{role:'user',content:prompt}],clientTurn:{text:prompt}},dir).then(value=>({value}),error=>({error}))
  try{
   let token
   for(let i=0;i<130;i++){
    const state=await snapshot()
    const run=state.runs.find(x=>x.id===rid)
    if(state.pendingQuestions.length){
     verify(state.pendingQuestions.length===1&&state.pendingQuestions[0].requestId===rid,'one owned prompt')
     token=state.pendingQuestions[0].id
     break
    }
    if(run&&run.state!=='running')break
    await page.waitForTimeout(400)
   }
   verify(token,'desktop has single pending question')
   phase='open one mobile answer card'
   const url=new URL('/natsum/',site)
   url.searchParams.set('workspace',dir)
   url.searchParams.set('session',sid)
   await mobile.goto(url.href,{waitUntil:'domcontentloaded',timeout:30000})
   const cards=mobile.locator('[data-elicitation-dialog-card]:visible')
   const option=cards.getByRole('option').filter({hasText:'ChoiceA'}).first()
   await option.waitFor({timeout:26000})
   const header=await remote('natsum/runs',watch,dir)
   verify(header.pendingQuestions.length===1&&header.pendingQuestions[0].id===token,'public and Mac same question')
   await mobile.waitForTimeout(8200)
   const pending=(await snapshot()).pendingQuestions
   verify(pending.length===1&&pending[0].id===token&&await cards.count()===1,'stable token and only one card')
   pass('same card, same identifier on Mac and public Pocket after retry window')
   phase='answer via public card'
   const response=mobile.waitForResponse(r=>r.url().endsWith('/question'),{timeout:22000})
   await option.click()
   const ack=await response
   const posted=ack.request().postDataJSON()
   verify(ack.ok()&&posted.id===token&&posted.requestId===rid,'mobile answer ownership')
   await cards.first().waitFor({state:'hidden',timeout:15000})
   verify((await snapshot()).pendingQuestions.length===0,'Mac answer settled')
   const end=await complete
   if(end.error)throw end.error
   verify(end.value.success&&end.value.id===rid&&end.value.output?.includes('ChoiceA'),'model final choice')
   const stored=await local('natsum/history',{op:'load',sessionId:sid},dir)
   verify(stored.turns.length===1&&stored.turns[0].id===rid&&stored.turns[0].answer.includes('ChoiceA'),'same Mac result')
   verifyReceipt(end.value,stored.turns[0],mode)
   await mobile.getByTestId('v4-stop').filter({visible:true}).last().waitFor({state:'hidden',timeout:13000})
   await mobile.getByText('等待确认',{exact:true}).filter({visible:true}).first().waitFor({state:'hidden',timeout:13000})
   verify(await cards.count()===0&&(await snapshot()).pendingQuestions.length===0,'no stale prompt')
   pass('answered on mobile web UI, matched desktop history and completion')
  }finally{await mobile.close()}
 }
 try{
  phase='entrance'
  const ok=await (await fetch(root+'/healthz')).json()
  verify(ok.ok,'local desktop offline')
  const entry=await page.goto(site+'/natsum/',{waitUntil:'domcontentloaded',timeout:35000})
  verify(entry.status()===401&&page.url()===site+'/natsum/','public entrance '+entry.status())
  verify(await page.locator('#dp-pass').isVisible(),'login form')
  pass('official signed-out login')
  phase='sign-in'
  const auth=page.waitForResponse(r=>r.url()===site+'/api/login'&&r.request().method()==='POST',{timeout:35000})
  phase='login form input'
  await page.fill('#dp-user',creds.username)
  await page.fill('#dp-pass',creds.password)
  creds.password=''
  phase='submit website login'
  await page.click('.dp-form button')
  phase='login HTTP'
  const response=await auth
  verify(response.ok(),'login status '+response.status())
  login=true
  phase='signed session'
  // The portal navigates on a successful login. Chromium may have already
  // discarded the previous page's response body by the time it is inspected.
  const identity=await ctx.request.get(site+'/api/session',{headers:{Origin:site},maxRedirects:0})
  verify(identity.ok(),'own site session '+identity.status())
  csrf=(await identity.json()).csrf_token
  verify(csrf,'session CSRF token')
  pass('website login')
  phase='desktop binding'
  const status=await ctx.request.get(site+'/api/harness/desktop-status',{headers:{Origin:site},maxRedirects:0})
  verify(status.ok(),'desktop status '+status.status())
  verify((await status.json()).desktop==='reachable','binding not reachable')
  pass('administrator desktop')
  phase='interactive mobile'
  await page.waitForFunction(()=>document.querySelector('#root > *')&&!document.querySelector('#dp-user'),null,{timeout:45000})
  for(let i=0;i<4;i++){
   const b=page.getByText(/^(跳过|开始使用)$/).first()
   await b.waitFor({timeout:i===0?4000:1300}).catch(()=>{})
   if(!await b.isVisible())break
   await b.click()
  }
  await page.locator('[contenteditable=true]:visible,textarea:visible,[data-testid=session-pane]:visible,[data-natsum-composer-stats]:visible').first().waitFor({timeout:30000})
  pass('390x844 composer')
  phase='remote account'
  const services=await remote('natsum/gloom',{service:'runtime',method:'describe',args:[]})
  verify(services.project?.includes('saveProject')&&services.project.includes('deleteProject'),'project operations')
  const catalog=await remote('workspace/info',{})
  verify(catalog.executors?.length===7&&catalog.executors.every(e=>e.ready),'loaded kernels')
  verify((await local('workspace/info',{})).root===catalog.root,'matched local root')
  pass('seven live desktop kernels')
  if(process.env.NATSUM_POCKET_READ==='1'){
   phase='test workspace'
   dir=await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(),'natsum-public-proof-')))
   const marker=String(randomInt(10000000,100000000))
   await fs.writeFile(path.join(dir,'probe.txt'),marker,{flag:'wx'})
   project=await projectOp('saveProject',{roots:[dir],reuseExistingRoot:false})
   verify(project.id&&project.roots.some(x=>x.rootPath===dir),'owned test workspace')
   const target=await remote('workspace/info',{},dir)
   verify(target.root===dir,'scoped desktop bridge')
   const name='Pocket '+randomUUID().slice(0,8)
   verify((await projectOp('saveProject',{id:project.id,name})).name===name,'rename')
   pass('remote project and selected workspace')
   phase='mode'
   const m=(await remote('natsum/models',{})).models.filter(v=>v.provider==='oMLX'&&v.loaded&&!v.loading)
   verify(m.length===1,'one active oMLX model required')
   const {sid,rid}=proof('pi')
   const mode=await remote('natsum/modes',{op:'permission',sessionId:sid,value:'read-only'},dir)
   const localMode=await local('natsum/modes',{op:'get',sessionId:sid},dir)
   verify(localMode.revision===mode.revision&&localMode.permissions.currentValue==='read-only','read-only ownership')
   pass('desktop read-only session sync')
   phase='read'
   const prompt='请只用一次 read 读取工作区内 probe.txt 文件，最终仅回复文件里的八位数。禁止执行命令、修改和联网。'
   const reply=await remote('natsum/chat',{sessionId:sid,requestId:rid,executor:'pi',task:'chat',modeRevision:mode.revision,provider:m[0].provider,model:m[0].id,effort:m[0].defaultEffort,messages:[{role:'user',content:prompt}],clientTurn:{text:prompt}},dir)
   verify(reply.success&&reply.read&&reply.output?.includes(marker),'model file result')
   const stored=await local('natsum/history',{op:'load',sessionId:sid},dir)
   verify(stored.turns?.length===1&&stored.turns[0].id===rid&&stored.turns[0].answer?.includes(marker),'verify desktop turn')
   pass('Pi read via public Pocket and desktop history match')
   verifyReceipt(reply,stored.turns[0],mode)
   if(process.env.NATSUM_POCKET_QUESTION==='1')await questionThroughMobile(m[0])
  }
 } finally {
  for(const {sid,rid,executor} of ownProofs){
   const taskOp=(method,extra={})=>local('natsum/gloom',{service:'tasks',method,executor,args:[{taskId:sid,workspacePath:dir,...extra}]},dir)
   try{
    const current=await local('natsum/runs',{op:'snapshot',sessionId:sid},dir)
    if(current.runs.some(x=>x.id===rid&&x.state==='running')){
     await local('natsum/chat/cancel',{requestId:rid},dir)
     for(let i=0;i<100;i++){
      const state=await local('natsum/runs',{op:'snapshot',sessionId:sid},dir)
      if(!state.runs.some(x=>x.id===rid&&x.state==='running'))break
      verify(i<99,'wait for proof cancellation')
      await page.waitForTimeout(150)
     }
    }
    const own=(await local('natsum/history',{op:'load',sessionId:sid},dir)).turns??[]
    if(own.length){
     verify(own.length===1&&own[0].id===rid,'isolated ownership')
     await taskOp('archiveTask')
     const p=await taskOp('previewArchivedTaskDeletion')
     verify(!p.blockedReason&&p.revision,'owned archived task')
     verify((await taskOp('permanentlyDeleteArchivedTask',{operationId:randomUUID(),revision:p.revision})).status==='deleted','own result')
     pass('own test turn removed')
    }
   }catch(e){console.log('cleanup test session',e.safe??e.name);cleanup=false}
  }
  if(dir&&project?.id&&cleanup){
   try{
    await projectOp('deleteProject',project.id)
    const list=await local('natsum/gloom',{service:'project',method:'readProjects',args:[]})
    verify(!list.some(v=>v.id===project.id),'project no longer active')
    pass('project removed on Mac')
   }catch(e){console.log('cleanup project',e.safe??e.name);cleanup=false}
  }
  if(dir&&cleanup)await fs.rm(dir,{recursive:true,force:true,maxRetries:3})
  if(!cleanup)console.log('own proof for cleanup',dir,ownProofs,project?.id)
  if(login&&csrf){
   const res=await ctx.request.post(site+'/api/logout',{data:{},headers:{Origin:site,'X-CSRF-Token':csrf},maxRedirects:0}).catch(()=>null)
   if(res?.ok())pass('isolated website session closed')
   else{console.log('logout',res?.status());cleanup=false}
  }
  await ctx.close()
  await browser.close()
 }
 verify(cleanup,'proof cleanup')
}
main().catch(e=>{console.error('failed',phase,e.safe??e.name,(/net::ERR_[A-Z_]+|[A-Z]+_TIMED_OUT|Timeout \d+ms|Target page, context or browser has been closed|Execution context was destroyed/.exec(e.message)||[])[0]??'',(e.stack?.match(/pocket-public.cjs:\d+:\d+/g)??[]).slice(0,3));process.exitCode=1})
