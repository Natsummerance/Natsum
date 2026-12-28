// Real mode RPC and Gloom + Dumps controls. Only run against an isolated local host.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('../frontend/gloom-app/node_modules/playwright-core')
const {origin, sid, mobile = false, controlledClaude = false} = JSON.parse(process.argv[2])
assert.equal(new URL(origin).hostname, '127.0.0.1')
assert.equal(new URL(origin).origin, origin)
const labels = {'read-only':'仅可查看', 'workspace-write':'工作区内修改', 'danger-full-access':'完全权限'}
async function main(){
  const browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME || (process.platform==='darwin'
    ? path.join(__dirname,'chrome-mac-fixture.sh') : undefined),headless:true,
    args:['--disable-background-networking','--no-proxy-server','--disable-breakpad']})
  const context=await browser.newContext({isMobile:mobile,hasTouch:mobile,viewport:mobile ? {width:390,height:844} : {width:1330,height:930},
    locale:'zh-CN',serviceWorkers:'block'})
  // The DeekSuck mount uses this same layout flag. Keep all requests on the isolated host.
  if(mobile)await context.addInitScript(()=>{window.__NATSUM_POCKET__=true})
  const page=await context.newPage()
  page.setDefaultTimeout(12000)
  const errors=[], launches=[]
  page.on('pageerror',err=>errors.push(err.name))
  await page.route('**/*',route=>{
    const u=new URL(route.request().url())
    if(u.origin!==origin)return route.abort()
    if((!controlledClaude&&u.pathname.endsWith('/chat'))||u.pathname.endsWith('/kernels')){
      launches.push(u.pathname)
      return route.abort()
    }
    return route.continue()
  })
  const seat=page.getByTestId('natsum-composer-tools').first()
  const permission=seat.getByRole('button').first()
  const hasLabel=async key=>(await permission.getAttribute('aria-label'))?.endsWith(labels[key])===true
  const actor=page.getByTestId('natsum-executor').first()
  const plan=page.getByTestId('chat-composer-session-action-plan').first()
  const plus=page.locator('[data-composer-action-menu] button:visible').first()
  const marker=page.getByTestId('v4-composer-plan-marker').first()
  const editor=page.locator('[contenteditable=true]:visible').last()
  const postal=async(action, data={})=>{
    const res=await page.request.post(origin+'/natsum-files/v1/'+action,{
      headers:{Origin:origin,'X-Natsum-Intent':'1'},data})
    assert.equal(res.status(),200,action)
    return (await res.json()).value
  }
  const response=op=>page.waitForResponse(r=>r.url().endsWith('/modes')&&r.request().postDataJSON()?.op===op)
  const settle=async(pending)=>{
    const r=await pending
    assert.equal(r.status(),200,r.request().postDataJSON().op)
    return (await r.json()).value
  }
  const choose=async name=>{
    if((await actor.innerText()).trim()!==name){
      await actor.click()
      await page.getByRole('option',{name,exact:true}).first().click()
    }
    await actor.getByText(name,{exact:true}).first().waitFor()
  }
  const teamMenu=async(expected,toggle=false)=>{
    const panel=page.getByTestId('composer-model-panel')
    const entry=panel.locator('[data-model-footer-action=agent-team]')
    await page.getByTestId('chat-model-select-trigger').first().click()
    await panel.waitFor()
    assert.equal(await entry.isVisible(),expected,'team toggle follows current kernel')
    if(toggle){
      const enabled=await entry.getAttribute('data-model-footer-action-selected')==='true'
      const change=response('team')
      change.catch(()=>{})
      await entry.click()
      assert.equal((await settle(change)).teamEnabled,!enabled)
    }else await page.keyboard.press('Escape')
    await panel.waitFor({state:'hidden'})
  }
  const verify=async(id,permissionKey,nativeMode,planning=false)=>{
    await page.waitForFunction(({id,permissionKey,nativeMode,planning})=>{
      const el=document.querySelector('[data-testid=natsum-composer-tools]')
      return el?.dataset.effectivePermission===permissionKey && el.dataset.effectiveExecutor===id
        && el.dataset.nativeMode===nativeMode && el.dataset.planActive===String(planning)
    },{id,permissionKey,nativeMode,planning})
    assert(await hasLabel(permissionKey),id)
    if(nativeMode)assert((await permission.getAttribute('title')).includes(nativeMode),id)
    assert.equal(await permission.isDisabled(),planning,id)
  }
  const select=async key=>{
    if(await hasLabel(key))return
    await permission.click()
    let pending=key==='danger-full-access'?undefined:response('permission')
    pending?.catch(()=>{})
    await page.getByText(labels[key],{exact:true}).last().click()
    if(key==='danger-full-access'){
      const confirm=page.getByText('启用完全权限',{exact:true}).last()
      assert(await confirm.isDisabled())
      await page.getByText('我已了解风险，并愿意继续',{exact:true}).click()
      pending=response('permission')
      pending.catch(()=>{})
      await confirm.click()
    }
    const applied=await settle(pending)
    assert.equal(applied.permissions.currentValue,key)
    assert.equal(applied.permissions.effectiveValue,key)
  }
  try{
    const info=await postal('workspace/info')
    const prefs=await postal('natsum/settings')
    const ready=info.executors.filter(k=>k.ready)
    assert.equal(ready.length,7,'requires 7 ready kernels in isolated host')
    await page.goto(origin+'/'+(sid?'?session='+encodeURIComponent(sid):''),{waitUntil:'domcontentloaded'})
    await permission.click({trial:true})
    if(controlledClaude){
      // The isolated driver holds the next model reply at each boundary. No timer or plan text determines state.
      assert(sid)
      await choose('自动路由')
      await select('workspace-write')
      const state=()=>postal('natsum/modes',{sessionId:sid,op:'get'})
      const initial=await state()
      assert(Number.isSafeInteger(initial.revision))
      console.log('initial revision',initial.revision)
      const peer=await context.newPage()
      await peer.route('**/*',route=>new URL(route.request().url()).origin===origin?route.continue():route.abort())
      const check=async(tab,planning,revision)=>{
        await tab.waitForFunction(({planning,revision})=>{
          const el=document.querySelector('[data-testid=natsum-composer-tools]')
          return el?.dataset.effectiveExecutor==='claude' && el.dataset.planActive===String(planning)
            && el.dataset.effectivePermission===(planning?'read-only':'workspace-write')
            && el.dataset.modeRevision===String(revision) && el.querySelector('button')?.disabled
        },{planning,revision},{timeout:18000})
        assert.equal(await tab.getByTestId('v4-composer-plan-marker').first().isVisible(),planning)
        assert.match(await tab.getByTestId('natsum-executor').first().innerText(),/自动路由/)
      }
      await editor.click()
      await page.keyboard.insertText('Check the isolated plan transition.')
      const accepted=page.waitForResponse(r=>r.url().endsWith('/chat'))
      accepted.catch(()=>{})
      if(mobile)await page.getByTestId('v4-composer-send').first().tap()
      else await page.keyboard.press('Enter')
      const response=await accepted
      assert.equal(response.status(),200)
      assert.equal(response.headers()['x-natsum-executor'],'claude')
      assert.equal(response.headers()['x-natsum-permission'],'workspace-write')
      assert.equal(response.headers()['x-natsum-plan-active'],'false')
      assert.equal(response.headers()['x-natsum-mode-revision'],String(initial.revision))
      await check(page,true,initial.revision+1)
      await peer.goto(origin+'/?session='+encodeURIComponent(sid),{waitUntil:'domcontentloaded'})
      await check(peer,true,initial.revision+1)
      const entered=await state()
      assert.equal(entered.permissions.effectiveValue,'read-only')
      console.log('observed enter')
      const card=peer.locator('[data-elicitation-dialog-card]:visible').first()
      await card.getByRole('option').first().click()
      await Promise.all([check(page,false,initial.revision+2),check(peer,false,initial.revision+2)])
      assert.equal((await state()).permissions.effectiveValue,'workspace-write')
      console.log('observed exit')
      await page.getByText('controlled session complete',{exact:true}).last().waitFor()
      await permission.click({trial:true})
      assert(await hasLabel('workspace-write'))
      assert.equal(await marker.count(),0)
      assert.equal(await seat.getAttribute('data-effective-executor'),null)
      await peer.close()
      assert.deepEqual(errors,[])
      console.log('PASS automatic Claude SDK plan entry, reconnect, approval and exit')
      return
    }
    let planCount=0
    for(const {id,name,capabilities:c} of ready){
      await choose(name)
      await teamMenu(c.teams===true)
      const modes={...c.permissionModes,...(prefs.values.approvalPrompts===false?{}:c.approvalPermissionModes)}
      assert(modes['read-only'],id)
      const supports=!!(modes.plan&&c.nativePlan&&c.planMode)
      assert.equal(supports,id!=='pi',id)
      for(const key of Object.keys(labels)){
        if(modes[key]){
          await select(key)
          await verify(id,key,modes[key])
        }else{
          await permission.click()
          assert.equal(await page.getByText(labels[key],{exact:true}).count(),0,id)
          await page.keyboard.press('Escape')
        }
      }
      const resume=modes['workspace-write']?'workspace-write':'read-only'
      await select(resume)
      await plus.click()
      if(supports){
        const pending=response('plan')
        await plan.click()
        const state=await settle(pending)
        assert.equal(state.plan.active,true)
        assert.equal(state.permissions.currentValue,resume)
        assert.equal(state.permissions.effectiveValue,'read-only')
        await marker.waitFor()
        await verify(id,'read-only',modes.plan,true)
        const next=response('plan')
        await marker.getByRole('button').click()
        const restored=await settle(next)
        assert.equal(restored.plan.active,false)
        assert.equal(restored.permissions.effectiveValue,resume)
        await marker.waitFor({state:'hidden'})
        await verify(id,resume,modes[resume])
        planCount++
      }else{
        assert.equal(await plan.count(),0)
        await page.keyboard.press('Escape')
        await editor.click()
        await page.keyboard.insertText('/plan')
        await editor.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
        assert.equal(await page.getByText('计划模式',{exact:true}).count(),0)
        for(const _ of '/plan')await page.keyboard.press('Backspace')
      }
      await select('read-only')
      console.log(id,'native modes and plan visibility passed')
    }
    assert.equal(planCount,6)
    const claude=ready.find(k=>k.id==='claude')
    const modes={...claude.capabilities.permissionModes,
      ...(prefs.values.approvalPrompts===false?{}:claude.capabilities.approvalPermissionModes)}
    await choose(claude.name)
    await select('workspace-write')
    await plus.click()
    const activate=response('plan')
    await plan.click()
    assert.equal((await settle(activate)).plan.active,true)
    await page.reload({waitUntil:'domcontentloaded'})
    await marker.waitFor()
    await verify('claude','read-only',modes.plan,true)
    const deactivate=response('plan')
    await marker.getByRole('button').click()
    assert.equal((await settle(deactivate)).plan.active,false)
    await page.reload({waitUntil:'domcontentloaded'})
    await verify('claude','workspace-write',modes['workspace-write'])
    assert.equal(await marker.count(),0)
    for (const name of ['自动路由','模型自主选择']){
      await choose(name)
      await teamMenu(true,true)
      await plus.click()
      const entering=response('plan')
      await plan.click()
      const state=await settle(entering)
      await marker.waitFor()
      assert.equal(state.permissions.effectiveValue,'read-only')
      assert(await permission.isDisabled())
      const narrowed=response('exitPlanReadOnly')
      await choose(ready.find(k=>k.id==='pi').name)
      const next=await settle(narrowed)
      assert.equal(next.plan.active,false)
      assert.equal(next.permissions.currentValue,'read-only')
      await marker.waitFor({state:'hidden'})
      await permission.click({trial:true})
      assert(await hasLabel('read-only'))
    }
    const defaults=async()=> (await postal('natsum/settings')).values.defaultPermission
    assert.equal(await defaults(),prefs.values.defaultPermission,'session permission must not change defaults')
    if(!mobile && prefs.values.defaultPermission!=='danger-full-access'){
      await page.evaluate(()=>window.dispatchEvent(new CustomEvent('natsum:open-settings',
        {detail:'agentBehavior',cancelable:true})))
      await page.getByTestId('natsum-default-permission').click()
      await page.getByRole('option',{name:labels['danger-full-access']}).last().click()
      const confirm=page.getByTestId('yolo-confirmation-confirm')
      await confirm.waitFor()
      assert(await confirm.isDisabled())
      await page.getByTestId('yolo-confirmation-cancel').click()
      await confirm.waitFor({state:'hidden'})
      assert.equal(await defaults(),prefs.values.defaultPermission)
    }
    const slash=async enabled=>{
      await page.reload({waitUntil:'domcontentloaded'})
      await permission.click({trial:true})
      await choose('自动路由')
      await plus.click()
      assert.equal(await plan.isVisible(),enabled)
      await page.keyboard.press('Escape')
      await editor.click()
      await page.keyboard.insertText('/')
      await page.getByText('/compact',{exact:true}).first().waitFor()
      for(const name of ['/plan','/goal']){
        assert.equal(await page.getByText(name,{exact:true}).first().isVisible(),enabled,name)
      }
      await page.keyboard.press('Backspace')
      await page.getByText('/compact',{exact:true}).first().waitFor({state:'hidden'})
    }
    await slash(true)
    const current=await postal('natsum/settings')
    await postal('natsum/settings',{expectedRevision:current.revision,
      patch:{'plugin.ui-plan':false,'plugin.ui-goal':false}})
    await slash(false)
    assert.deepEqual(errors,[])
    assert.deepEqual(launches,[])
    console.log('PASS',mobile?'mobile':'desktop','seven kernels, six native plans, auto, model choice')
  }catch(error){
    if(process.env.NATSUM_TEST_MODE_SCREEN){
      const file=path.join(process.env.NATSUM_TEST_MODE_SCREEN,mobile?'mobile.png':'desktop.png')
      await page.screenshot({path:file,timeout:2500}).catch(()=>{})
    }
    throw error
  }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
