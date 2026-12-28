// Run only on an owned, isolated Pocket proof session. No credentials, prompts or model calls.
'use strict'
const assert = require('node:assert/strict')
const labels = {'read-only':'仅可查看', 'workspace-write':'工作区内修改', 'danger-full-access':'完全权限'}
const kernels = ['pi','claude','codex','zcode','opencode','dsh','loop']

function checkState(state, sid, grant, active) {
  assert(state?.sessionId === sid, 'wrong proof session')
  assert(Number.isSafeInteger(state.revision))
  assert.equal(state.plan.active, active)
  assert.equal(state.permissions.currentValue, grant)
  assert.equal(state.permissions.effectiveValue, active ? 'read-only' : grant)
}

async function checkKernelSwitch(page, options) {
  const {sid, prefix = '/', desktop, desktopChange, log = () => {}, allowFull = true, verifyRecovery = false} = options
  const selected = options.onlyKernels ?? kernels
  assert(Array.isArray(selected) && selected.length && selected.every(id => kernels.includes(id)))
  assert.equal(new Set(selected).size, selected.length)
  const current = new URL(page.url())
  const local = current.hostname === '127.0.0.1' && current.protocol === 'http:'
  assert(local ? prefix === '/' : current.origin === 'https://ai.iphone5.cn' && /^\/natsum\/devices\/[a-f0-9]{32}\/$/.test(prefix))
  assert(current.pathname === prefix && /^[a-zA-Z0-9_-]{1,100}$/.test(sid) && current.searchParams.get('session') === sid)
  const rpc = current.origin + prefix + 'natsum-files/v1/'
  const endpoint = rpc + 'natsum/modes'
  const request = {sessionId:sid, op:'get'}
  const report = {kernels:[], permissions:0, plans:0, routeExits:0, receipts:0,
    desktopChecks:0, restoredPlans:0, crossKernelSwitches:0, peerChanges:0}
  const actor = page.getByTestId('natsum-executor').first()
  const seat = page.getByTestId('natsum-composer-tools').first()
  const permission = seat.getByRole('button').first()
  const plus = page.locator('[data-composer-action-menu] button:visible').first()
  const plan = page.getByTestId('chat-composer-session-action-plan').first()
  const marker = page.getByTestId('v4-composer-plan-marker').first()
  // 只观察测试会话的写回执。CDP 在大量订阅响应间可能先释放已读过的正文。
  // 浏览器仍按原样收到原始 Response。克隆件用完立即移除，决不重放变更请求。
  const observe = ({endpoint,sid}) => {
    if (window.__modeProof || location.origin!==new URL(endpoint).origin) return
    const receipts = new Map()
    const native = window.fetch
    window.__modeProof = {receipts,stop:()=>{window.fetch=native; delete window.__modeProof}}
    window.fetch = function(...args) {
      const pending = native.apply(this,args)
      const init = args[1]
      if (init?.method !== 'POST' || typeof init.body !== 'string' ||
          new URL(args[0]?.url??args[0],location.href).href !== endpoint) return pending
      const body = JSON.parse(init.body)
      if (body.sessionId!==sid || body.op==='get') return pending
      const stamp = body.op + ':' + body.expectedRevision
      const began = Date.now()
      receipts.set(stamp,pending.then(r=>r.clone().json()).then(({value:v})=>({
        sessionId:v.sessionId,revision:v.revision,planExecutor:v.planExecutor,plan:{active:v.plan.active},
        permissions:{currentValue:v.permissions.currentValue,effectiveValue:v.permissions.effectiveValue},
      })).catch(error=>({failed:error.name,elapsed:Date.now()-began})))
      return pending
    }
  }
  await page.addInitScript(observe,{endpoint,sid})
  await page.evaluate(observe,{endpoint,sid})
  const initial = await page.evaluate(async ({rpc,request,prefix}) => {
    if (window.__NATSUM_POCKET__ !== true || (window.__NATSUM_BASE_PATH__ || '/') !== prefix
      || new URL(rpc).origin !== location.origin || location.pathname !== prefix) throw Error('not the Pocket proof mount')
    const root = new URL(location.href).searchParams.get('workspace')
    const headers = {'Content-Type':'application/json'}
    if (root?.startsWith('/')) headers['X-Natsum-Workspace'] = encodeURIComponent(root)
    const call = async (op, body = {}) => {
      const r = await fetch(rpc + op, {method:'POST', credentials:'same-origin', redirect:'error', headers,
        signal:AbortSignal.timeout(45000), body:JSON.stringify(body)})
      if (!r.ok) throw Error('initial '+op+' '+r.status)
      return (await r.json()).value
    }
    const [info, prefs, mode] = await Promise.all([call('workspace/info'), call('natsum/settings'), call('natsum/modes',request)])
    return {mode, approvals:prefs.values.approvalPrompts !== false, entries:info.executors.filter(k => k.ready)
      .map(({id,name,capabilities:c}) => {
        const p = c.presetCapabilities?.[mode.preset] ?? {}
        return {id, name, modes:p.permissionModes ?? c.permissionModes, approvals:p.approvalPermissionModes ?? c.approvalPermissionModes,
          supportsPlan:!!((p.nativePlan ?? c.nativePlan) && (p.planMode ?? c.planMode))}
      })}
  }, {rpc,request,prefix})
  const names = {auto:'自动路由', model:'模型自主选择'}
  const entries = new Map(initial.entries.map(k => [k.id,k]))
  for (const {id,name} of initial.entries) names[id] = name
  for (const id of selected) assert(entries.has(id), 'kernel not ready: '+id)
  const original = initial.mode.permissions.currentValue
  assert(['read-only','workspace-write'].includes(original), 'expected a restricted proof session')
  checkState(initial.mode, sid, original, false)
  const getState = async () => {
    if (desktop) {
      const state = await desktop({...request})
      report.desktopChecks++
      return state
    }
    return page.evaluate(async ({endpoint,request}) => {
      const root = new URL(location.href).searchParams.get('workspace')
      const headers = {'Content-Type':'application/json'}
      if (root?.startsWith('/')) headers['X-Natsum-Workspace'] = encodeURIComponent(root)
      const r = await fetch(endpoint,{method:'POST',credentials:'same-origin',redirect:'error',headers,
        signal:AbortSignal.timeout(45000),body:JSON.stringify(request)})
      if (!r.ok) throw Error('mode snapshot '+r.status)
      return (await r.json()).value
    }, {endpoint,request})
  }
  let state = initial.mode
  const match = async (grant, active) => {
    checkState(state,sid,grant,active)
    const saved = await getState()
    checkState(saved,sid,grant,active)
    assert.equal(saved.revision,state.revision)
    assert.equal(saved.planExecutor,state.planExecutor)
  }
  const verify = async (id, grant, active = false) => {
    const current = active ? 'read-only' : grant
    const key = active ? 'plan' : current
    const k = entries.get(id)
    const nativeMode = k && ((key === 'read-only' && !active && k.approvals?.[key]) || k.modes[key])
    if (k) assert(nativeMode, 'missing native mode '+id+' '+key)
    await page.waitForFunction(expected => {
      const el = document.querySelector('[data-testid=natsum-composer-tools]')
      const selector = document.querySelector('[data-testid=natsum-executor]')
      const button = el?.querySelector('button')
      return selector?.innerText.trim() === expected.label && !selector.disabled &&
        el?.dataset.modeRevision === expected.revision && el.dataset.planActive === String(expected.active) &&
        el.dataset.effectivePermission === expected.current && el.dataset.effectiveExecutor === expected.id &&
        el.dataset.nativeMode === expected.nativeMode && button?.disabled === expected.active &&
        button?.getAttribute('aria-label')?.endsWith(expected.permission) &&
        !!document.querySelector('[data-testid=v4-composer-plan-marker]') === expected.active
    }, {id:k?.id,label:names[id],revision:String(state.revision),active,current,nativeMode,permission:labels[current]})
    if (nativeMode) assert((await permission.getAttribute('title'))?.includes(nativeMode), id+' native mode hint')
    if (active) await marker.waitFor()
  }
  const mutate = async (op, action, grant, active, executor) => {
    const [r] = await Promise.all([page.waitForResponse(res => {
      if (res.url() !== endpoint || res.request().method() !== 'POST') return false
      const body = res.request().postDataJSON()
      return body.sessionId === sid && body.op === op
    }), action()]).catch(async error=>{
      const applied=await getState().catch(()=>null)
      log('unconfirmed '+op+' previous '+state.revision+' desktop '+(applied?.revision??'unknown'))
      throw error
    })
    const body = r.request().postDataJSON()
    assert.equal(body.expectedRevision,state.revision,op+' previous version')
    if (executor) assert.equal(body.executor,executor,op+' chosen kernel')
    assert.equal(r.status(),200,op+' HTTP status')
    const applied = await page.evaluate(async stamp=>{
      const receipts=window.__modeProof.receipts
      const data=await receipts.get(stamp)
      receipts.delete(stamp)
      return data
    },op+':'+state.revision)
    if (!applied || applied.failed) {
      log('receipt '+op+' '+(applied?.failed??'missing')+' '+(applied?.elapsed??0)+' ms')
      throw Error('unreadable native response')
    }
    assert.equal(applied.revision,state.revision+1,op+' committed version')
    state = applied
    report.receipts++
    await match(grant,active)
  }
  const choose = async id => {
    if ((await actor.innerText()).trim() === names[id]) return
    await actor.tap()
    await page.getByRole('option',{name:names[id],exact:true}).first().tap()
    await actor.getByText(names[id],{exact:true}).first().waitFor()
  }
  const set = async (id,key) => {
    if (state.permissions.currentValue !== key) {
      await permission.tap()
      let item = page.getByText(labels[key],{exact:true}).last()
      if (key === 'danger-full-access') {
        await item.tap()
        item = page.getByText('启用完全权限',{exact:true}).last()
        assert(await item.isDisabled(),'risk confirmation must start disabled')
        await page.getByText('我已了解风险，并愿意继续',{exact:true}).tap()
      }
      await mutate('permission',() => item.tap(),key,false,id)
    }
    await verify(id,key)
  }
  const enter = async (id, grant) => {
    await plus.tap()
    await mutate('plan',() => plan.tap(),grant,true,id)
    await verify(id,grant,true)
  }
  const exit = async (id, grant) => {
    await mutate('plan',() => marker.getByRole('button').tap(),grant,false)
    await verify(id,grant)
  }
  await actor.tap({trial:true})
  const originalActor = (await actor.innerText()).trim()
  const restoreId = Object.keys(names).find(id => names[id] === originalActor)
  assert(restoreId,'unrecognized initial executor')
  await match(original,false)
  const guard = route => {
    const body = route.request().postDataJSON()
    return body.op === 'get' || body.sessionId === sid ? route.fallback() : route.abort()
  }
  await page.route(endpoint,guard)
  try {
    for (const id of selected) {
      log('checking '+id)
      const k = entries.get(id)
      await choose(id)
      await verify(id,state.permissions.currentValue)
      for (const key of Object.keys(labels)) {
        if (!allowFull && key === 'danger-full-access') continue
        await set(id,key)
        report.permissions++
      }
      await set(id,'workspace-write')
      if (id === 'pi') {
        assert(!k.supportsPlan && !k.modes.plan)
        await plus.tap()
        assert.equal(await plan.count(),0,'Pi plan action must be absent')
        await page.keyboard.press('Escape')
      } else {
        assert(k.supportsPlan && k.modes.plan,id+' plan capability')
        await enter(id,'workspace-write')
        await exit(id,'workspace-write')
        report.plans++
      }
      await set(id,'read-only')
      report.kernels.push(id)
      log('verified '+id+' permissions and '+(id==='pi'?'hidden plan':'plan restoration'))
    }
    if (selected.includes('pi')) {
      for (const route of ['auto','model']) {
        await choose(route)
        await set(route,'workspace-write')
        await enter(route,'workspace-write')
        await mutate('exitPlanReadOnly',() => choose('pi'),'read-only',false)
        await verify('pi','read-only')
        report.routeExits++
        log('verified '+route+' to Pi read-only exit')
      }
    }
    if (verifyRecovery) {
      const compatible = selected.filter(id => id !== 'pi')
      assert(compatible.length >= 2)
      await choose(compatible[0])
      await set(compatible[0],'workspace-write')
      await enter(compatible[0],'workspace-write')
      for (const id of [...compatible.slice(1),'auto','model']) {
        await mutate('selectPlanExecutor',() => choose(id),'workspace-write',true,id)
        assert.equal(state.planExecutor,id)
        await verify(id,'workspace-write',true)
        report.crossKernelSwitches++
        if (id === compatible[1] || id === 'auto') {
          await page.reload({waitUntil:'domcontentloaded',timeout:90000})
          await verify(id,'workspace-write',true)
          await match('workspace-write',true)
          report.restoredPlans++
          log('recovered active '+id+' plan after reload')
        }
      }
      await exit('model','workspace-write')
      if (desktopChange && selected.includes('pi')) {
        // The phone must receive desktop changes via its normal snapshot stream. No reload or event injection.
        await choose('pi')
        await verify('pi','workspace-write')
        const peer = async (op, data, id, active) => {
          const before = state.revision
          state = await desktopChange({op,sessionId:sid,expectedRevision:before,...data})
          assert.equal(state.revision,before+1)
          checkState(state,sid,'workspace-write',active)
          await verify(id,'workspace-write',active)
          report.peerChanges++
        }
        await peer('plan',{active:true,executor:compatible[0]},compatible[0],true)
        await peer('selectPlanExecutor',{executor:'auto'},'auto',true)
        await peer('plan',{active:false},'auto',false)
        log('received desktop plan start, route switch and exit without reloading')
      }
    }
    await choose(restoreId)
    await set(restoreId,original)
    await match(original,false)
    log('mode receipt checks '+report.receipts)
    return report
  } finally {
    await page.unroute(endpoint,guard)
    await page.evaluate(()=>window.__modeProof?.stop()).catch(()=>{})
  }
}
module.exports = {checkKernelSwitch}

// CLI is intentionally loopback-only. Formal membership proofs call the helper in
// their own nonpersistent authenticated context and never pass a login to argv.
async function local() {
  const {origin, sid} = JSON.parse(process.argv[2])
  assert(new URL(origin).origin === origin && new URL(origin).hostname === '127.0.0.1')
  const {chromium} = require('../frontend/gloom-app/node_modules/playwright-core')
  const path = require('node:path')
  const browser = await chromium.launch({headless:true, executablePath:process.platform === 'darwin'
    ? path.join(__dirname,'chrome-mac-fixture.sh') : process.env.NATSUM_CHROME,
    args:['--disable-background-networking','--no-proxy-server','--disable-breakpad']})
  try {
    const context = await browser.newContext({isMobile:true,hasTouch:true,locale:'zh-CN',serviceWorkers:'block',
      viewport:{width:390,height:844}})
    await context.addInitScript(() => {window.__NATSUM_POCKET__ = true})
    const unexpected = []
    await context.route('**/*',route => {
      const url = new URL(route.request().url())
      if (url.origin === origin && !/\/(chat|kernels)$/.test(url.pathname)) return route.continue()
      unexpected.push('unexpected dispatch')
      return route.abort()
    })
    const page = await context.newPage()
    page.setDefaultTimeout(16000)
    page.on('pageerror',error => unexpected.push(error.name))
    await page.goto(origin+'/?session='+encodeURIComponent(sid),{waitUntil:'domcontentloaded'})
    await page.getByText('Pocket kernel fixture',{exact:true}).first().waitFor()
    const post = async data => {
      const response = await page.request.post(origin+'/natsum-files/v1/natsum/modes',
        {headers:{Origin:origin,'X-Natsum-Intent':'1'},data})
      assert.equal(response.status(),200)
      return (await response.json()).value
    }
    const report = await checkKernelSwitch(page,{sid,desktop:post,desktopChange:post,verifyRecovery:true,log:console.log})
    assert.deepEqual(report.kernels,kernels)
    assert.equal(report.permissions,21)
    assert.equal(report.plans,6)
    assert.equal(report.routeExits,2)
    assert.equal(report.restoredPlans,2)
    assert.equal(report.crossKernelSwitches,7)
    assert.equal(report.peerChanges,3)
    assert.deepEqual(unexpected,[])
    console.log(JSON.stringify(report))
    await context.close()
  } finally {await browser.close()}
}
if (require.main === module) local().catch(error => {console.error(error);process.exitCode = 1})
