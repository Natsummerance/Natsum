// Driven only by live_pocket_members.py. No traces, screenshots or account values on stdout.
'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const readline = require('node:readline')
const {chromium} = require('../frontend/gloom-app/node_modules/playwright-core')
const {readProof} = require('./pocket-device-browser.cjs')
const {checkKernelSwitch} = require('./pocket-kernel-switch.cjs')
const site='https://ai.iphone5.cn'
const lines=readline.createInterface({input:process.stdin,terminal:false})[Symbol.asyncIterator]()
const send=o=>process.stdout.write(JSON.stringify(o)+'\n')
const receive=async()=>JSON.parse((await lines.next()).value)
let phase='launch'
const log=message=>{phase=message;send({message})}
async function desktop(device,op) {
  send({device,op})
  return receive()
}
async function prove() {
  assert.equal(process.env.NATSUM_PUBLIC_MEMBERS,'1')
  const {kind,members}=await receive()
  const complete=kind==='final', recover=['resume','final'].includes(kind)
  assert.equal(members.length,2)
  assert.equal(members[0].sid,members[1].sid)
  assert.notEqual(members[0].prefix,members[1].prefix)
  const browser=await chromium.launch({headless:true,
    executablePath:process.platform==='darwin'?path.join(__dirname,'chrome-mac-fixture.sh'):process.env.NATSUM_CHROME,
    args:['--disable-background-networking','--disable-breakpad']})
  const ctx=await browser.newContext({isMobile:true,hasTouch:true,viewport:{width:390,height:844},
    serviceWorkers:'block',locale:'zh-CN'})
  let offline=false,submitted=0,cancelled=0,js=0,revoking=false
  const errors={}
  const responseKinds=new Set()
  let matchedPlugins=0
  let tapId
  const timing=new WeakMap(),flight=new Set(),writes=[]
  const traffic=()=>{
    const counts={assets:0,events:0,modes:0,runs:0,panel:0,other:0}
    for(const req of flight){
      const path=new URL(req.url()).pathname
      if(req.method()==='GET')counts.assets++
      else if(path.endsWith('/modes'))counts.modes++
      else if(path.endsWith('/runs'))counts.runs++
      else if(path.endsWith('/gloom')){
        if(req.postDataJSON()?.service==='events')counts.events++
        else counts.panel++
      }else counts.other++
    }
    return Object.entries(counts).map(([k,n])=>k+':'+n).join(' ')
  }
  const latency=req=>Date.now()-(timing.get(req)??Date.now())
  ctx.on('page',p=>p.on('pageerror',()=>js++))
  ctx.on('requestfinished',r=>flight.delete(r))
  ctx.on('requestfailed',r=>{
    flight.delete(r)
    if(!offline && !revoking && r.url().endsWith('/modes')){
      const reason=String(r.failure()?.errorText).match(/net::ERR_[A-Z_]+/)?.[0]??'connection'
      const op=r.postDataJSON()?.op
      const name=['get','plan','permission','selectPlanExecutor','exitPlanReadOnly'].includes(op)?op:'mode'
      send({message:'mode request failed '+name+' '+reason+' '+latency(r)+' ms '+flight.size+' in flight'})
    }
  })
  ctx.on('request',r=>{
    timing.set(r,Date.now())
    flight.add(r)
    if(r.url().endsWith('/chat'))submitted++
    if(r.url().endsWith('/chat/cancel'))cancelled++
  })
  ctx.on('response',r=>{
    if(new URL(r.url()).pathname.endsWith('/assets/dumps/plugins.js')&&
       r.headers()['x-pocket-cache']==='matched-frontend' && r.status()===200)matchedPlugins++
    if(!offline&&!revoking&&r.url().endsWith('/modes')&&r.request().postDataJSON()?.op!=='get'){
      const elapsed=latency(r.request())
      writes.push(elapsed)
      if(elapsed>=4000 || r.status()!==200) send({message:'mode write HTTP '+r.status()+' '+elapsed+' ms '+traffic()})
    }
    if(!offline&&!revoking&&(r.status()===429||r.status()>=500)){
      const api=new URL(r.url()).pathname.split('/').at(-1)
      errors[r.status()]=(errors[r.status()]||0)+1
      const req=r.request()
      const body=api==='gloom'?req.postDataJSON():null
      const kind=[api,body?.service,body?.method].filter(k=>/^[a-zA-Z-]{1,35}$/.test(k??'')).join('.')
      const resource=req.resourceType()
      const asset=api.match(/^([A-Za-z.]{1,32})(?:-[A-Za-z0-9_-]{8,})?\.(js|css|woff2|ico|png|svg)$/)
      const key=(kind||asset?.[1]||'other')+' '+resource+' '+r.status()
      if(responseKinds.size<25&&!responseKinds.has(key)){
        responseKinds.add(key)
        const elapsed=latency(req)
        const info='upstream '+key+' '+elapsed+' ms'
        // Report a known machine error category only. Never emit a gateway body, path or identifier.
        const supported=['dsh_unavailable','natsum_admission_timeout','device_offline','device_reconnected',
          'upstream_error','invalid_upstream_response','account_rate_limited','service_unavailable']
        void r.json().then(data=>send({message:info+' '+(supported.includes(data?.error?.code)?data.error.code:'other')}))
          .catch(()=>send({message:info+' unreadable'}))
      }
    }
  })
  await ctx.route('**/*',r=>{
    const req=r.request(),url=new URL(req.url())
    if(url.origin!==site)return r.abort()
    if(url.pathname.endsWith('/chat')){
      const d=members.find(m=>url.pathname===m.prefix+'natsum-files/v1/natsum/chat')
      const payload=req.postDataJSON()
      if(!d||payload.provider!=='oMLX'||payload.model!==d.model||payload.executor!=='pi'||
          payload.sessionId!==d.sid)return r.abort()
      if(phase==='mobile composer submission'){
        if(tapId||d!==members[1])return r.abort()
        tapId=payload.requestId
      }else if(payload.requestId!==d.rid)return r.abort()
    }
    return r.continue()
  })
  const editor=p=>p.locator('[contenteditable=true]:visible').last()
  const view=(p,value)=>p.getByText(value,{exact:false}).first()
  const checkPage=async(p,d)=>{
    await view(p,d.marker).waitFor()
    await p.getByTestId('natsum-composer-tools').first().waitFor()
    await editor(p).waitFor()
    await p.waitForFunction(()=>document.querySelector('[data-testid=chat-model-select-trigger]')
      ?.getAttribute('aria-label')?.startsWith('oMLX/'))
    assert(!await view(p,members.find(m=>m!==d).marker).isVisible())
  }
  const fresh=async i=>{
    const d=members[i]
    assert.match(d.prefix,/^\/natsum\/devices\/[a-f0-9]{32}\/$/)
    const p=await ctx.newPage()
    active=p
    p.setDefaultTimeout(52000)
    p.setDefaultNavigationTimeout(112000)
    if(complete) {
      phase='member form'
      await p.goto(site+'/natsum/',{waitUntil:'domcontentloaded'})
      assert.equal(new URL(p.url()).pathname,'/natsum/')
      assert.equal(new URL(p.url()).origin,site)
      await p.locator('#dp-user').fill(d.login.username)
      await p.locator('#dp-pass').fill(d.login.password)
      const accepted=p.waitForResponse(r=>r.url()===site+'/api/login' && r.request().method()==='POST')
      await p.locator('form[data-dp-form=login] button[type=submit]').tap()
      assert.equal((await accepted).status(),200)
      await p.waitForURL(u=>u.origin===site&&u.pathname===d.prefix,{waitUntil:'domcontentloaded'})
      log('pass mobile form and own default device '+(i+1))
    } else {
      await ctx.addCookies([{name:'deeksuck_session',value:d.cookie,url:site+'/',httpOnly:true,secure:true}])
      await p.goto(site+'/natsum/',{waitUntil:'domcontentloaded'})
    }
    phase='composer '+(i+1)
    assert.equal(new URL(p.url()).pathname,d.prefix)
    assert(await p.evaluate(prefix=>window.__NATSUM_POCKET__===true && window.__NATSUM_BASE_PATH__===prefix,d.prefix))
    for(let j=0;j<4;j++) {
      const b=p.getByText(/^(跳过|开始使用)$/).first()
      await b.waitFor({timeout:j?750:2600}).catch(()=>{})
      if(!await b.isVisible())break
      await b.tap()
    }
    try{await editor(p).waitFor()}catch(error){
      const status=await p.evaluate(()=>[document.readyState,document.scripts.length,
        document.querySelectorAll('button').length,document.querySelectorAll('[contenteditable=true]').length,
        document.body?.innerText?.length,Boolean(window.__NATSUM_POCKET__)].join(' '))
      log('composer status '+status)
      throw error
    }
    log('only local read '+(i+1))
    const proof=await readProof(p,d)
    if(!proof.ok) {
      if(/^[a-zA-Z 0-9_-]{1,68}$/.test(proof.error||''))phase+=' '+proof.error
      throw Error()
    }
    assert(await desktop(i,'receipt'))
    phase='load member session '+(i+1)
    log('pass desktop result '+(i+1)+' in '+proof.ms+' ms opening history')
    await p.goto(site+d.prefix+'?session='+encodeURIComponent(d.sid),{waitUntil:'domcontentloaded'})
    await checkPage(p,d)
    log('pass native read and matching desktop history '+(i+1))
    return p
  }
  const logout=async page=>{
    if(!complete){
      await ctx.clearCookies()
      return
    }
    const ok=await page.evaluate(async()=>{
      const s=await (await fetch('/api/session',{cache:'no-store'})).json()
      if(!s.authenticated||s.user.role!=='member')return false
      const r=await fetch('/api/logout',{method:'POST',headers:{'X-CSRF-Token':s.csrf_token,'Content-Type':'application/json'},body:'{}'})
      return r.ok && !(await (await fetch('/api/session',{cache:'no-store'})).json()).authenticated
    })
    assert(ok)
  }
  const match=async(p,state)=>{
    await p.waitForFunction(({revision,active,value})=>{
      const seat=document.querySelector('[data-testid=natsum-composer-tools]')
      return seat?.dataset.modeRevision===String(revision)&&seat.dataset.planActive===String(active)
        &&seat.dataset.effectivePermission===value&&seat.querySelector('button')?.disabled===active
        &&!!document.querySelector('[data-testid=v4-composer-plan-marker]')===active
    },{revision:state.revision,active:state.plan.active,value:state.permissions.effectiveValue})
  }
  let active
  try{
    const a=await fresh(0)
    if(kind!=='fast') {
      phase='kernel switch'
      const m=members[0]
      const r=await checkKernelSwitch(a,{sid:m.sid,prefix:m.prefix,verifyRecovery:recover,
        desktop:({sessionId,op})=>{
          assert.equal(sessionId,m.sid)
          assert.equal(op,'get')
          return desktop(0,'modes')
        },desktopChange:body=>desktop(0,body),log})
      assert.equal(r.kernels.length,7)
      assert.equal(r.plans,6)
      assert.equal(r.permissions,21)
      log('pass 7 kernels 21 grants 6 plans '+r.receipts+' writes '+r.desktopChecks+
        ' desktop checks '+r.crossKernelSwitches+' active switches '+r.restoredPlans+' reloads '+r.peerChanges+' peer changes')
    }
    phase='temporary member input'
    const draft='draft-'+members[0].rid
    await editor(a).tap()
    await a.keyboard.insertText(draft)
    await a.waitForFunction(value=>Object.values(localStorage).some(s=>s.includes(value)),draft)
    if(recover){
      phase='desktop mode change'
      const ready=await desktop(0,'workspace-write')
      await match(a,ready)
      phase='offline plan'
      offline=true
      await ctx.setOffline(true)
      await a.evaluate(()=>window.dispatchEvent(new Event('focus')))
      const activePlan=await desktop(0,'enter')
      assert(activePlan.plan.active)
      assert.equal(activePlan.permissions.effectiveValue,'read-only')
      await ctx.setOffline(false)
      await match(a,activePlan)
      assert.equal((await editor(a).innerText()).trim(),draft)
      assert((await a.getByTestId('natsum-executor').first().innerText()).includes('Claude'))
      log('pass offline phone regained desktop plan with draft')
      phase='live desktop plan exit'
      const exited=await desktop(0,'exit')
      assert.equal(exited.permissions.effectiveValue,'workspace-write')
      await match(a,exited)
      phase='original Pocket connection interrupted'
      assert(await desktop(0,'reconnect'))
      const restored=await desktop(0,'read-only')
      await match(a,restored)
      await checkPage(a,members[0])
      assert.equal((await editor(a).innerText()).trim(),draft)
      offline=false
      log('pass live encrypted tunnel reconnected without a reload or lost draft')
    }
    phase='logout first'
    revoking=true
    await logout(a)
    active=null
    await a.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await a.getByRole('button',{name:'返回 Pocket'}).waitFor()
    assert(!await view(a,members[0].marker).isVisible())
    assert(!await editor(a).isVisible())
    log('pass old tab hides the first session after logout')
    await a.close()
    revoking=false
    const b=await fresh(1)
    assert(!(await editor(b).innerText()).includes(draft))
    assert(!await view(b,members[0].marker).isVisible())
    if(recover){
      phase='mobile composer submission'
      const seat=b.getByTestId('natsum-composer-tools').first()
      await b.waitForFunction(()=>{
        const t=document.querySelector('[data-testid=natsum-composer-tools]')
        return t?.dataset.effectiveExecutor==='pi' && t.dataset.effectivePermission==='read-only'
      })
      assert.equal(await seat.getAttribute('data-plan-active'),'false')
      await editor(b).tap()
      await b.keyboard.insertText('只调用 read 工具读取 tap.txt，只回答里面的九位数字。不要执行命令、修改文件或联网。')
      await b.getByTestId('v4-composer-send').first().tap()
      await view(b,members[1].tap).waitFor({timeout:96000})
      await b.getByTestId('v4-stop').first().waitFor({state:'hidden'})
      await b.getByTestId('v4-composer-send').first().waitFor()
      assert(tapId)
      send({device:1,op:'receipt',tapId})
      assert(await receive())
      log('pass mobile composer tap returned a second native file result once')
    }
    assert.equal(submitted,recover?3:2)
    assert.equal(cancelled,0)
    assert.equal(js,0)
    assert.equal(Object.values(errors).reduce((total,n)=>total+n,0),0)
    log('pass same browser second account '+submitted+' single submissions 0 cancellations or active errors')
  } finally {
    revoking=true
    if(offline)await ctx.setOffline(false)
    if(complete&&active)await logout(active).catch(()=>{})
    await browser.close()
    send({message:'matched built-in plugin loads '+matchedPlugins})
    writes.sort((a,b)=>a-b)
    if(writes.length)send({message:'mode response headers ms count '+writes.length+
      ' median '+writes[Math.floor(writes.length/2)]+' max '+writes.at(-1)})
    send({message:'browser counts posts '+submitted+' cancellations '+cancelled+' JS '+js+
      ' active HTTP '+Object.entries(errors).map(([k,n])=>k+':'+n).join(',')})
  }
}
prove().then(()=>process.exit(0),e=>{
  const frame=String(e.stack||'').split('\n').find(s=>/pocket-(members|kernel-switch)\.cjs:\d+/.test(s))
  const location=frame?.match(/pocket-(?:members|kernel-switch)\.cjs:\d+/)?.[0]||'browser'
  send({message:'failed '+phase.slice(0,68)+' '+e.name+' '+location})
  process.exit(1)
})
