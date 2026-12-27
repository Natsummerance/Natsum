// Same origin and the same workspace/session IDs on purpose. Never run against a user profile.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('../frontend/gloom-app/node_modules/playwright-core')
const {origin, sid} = JSON.parse(process.argv[2])
assert.equal(new URL(origin).hostname, '127.0.0.1')
assert.equal(new URL(origin).origin, origin)
const first = '/natsum/devices/' + '1'.repeat(32) + '/'
const second = '/natsum/devices/' + '2'.repeat(32) + '/'
const admin = '/natsum/'

async function check(browser, scenario) {
  const context = await browser.newContext({isMobile:true, hasTouch:true, viewport:{width:390,height:844},
    locale:'zh-CN',serviceWorkers:'block'})
  await context.addInitScript(() => {
    window.__NATSUM_POCKET__ = true
    window.__NATSUM_BASE_PATH__ = location.pathname
  })
  const page = await context.newPage()
  page.setDefaultTimeout(12000)
  let blocked = false, lost = false, checks = 0, changes = 0, snapshots = 0
  let renewed = false, interrupted, resumed
  const pageErrors = []
  page.on('pageerror', e=>pageErrors.push(e.name))
  try {
    await page.route('**/*', async route => {
      const request=route.request(), url=new URL(request.url())
      if(url.origin!==origin)return route.abort()
      const mount=[first,second,admin].find(p=>url.pathname.startsWith(p))
      if(!mount)return route.continue()
      url.pathname=url.pathname.slice(mount.length-1)
      if(url.pathname.endsWith('/workspace/info')){
        checks++
        if(blocked)return route.fulfill(scenario==='renew'?
          {status:409,json:{error:{code:'device_reconnected'}}}:
          {status:503,json:{error:{code:'dsh_unavailable'}}})
      }
      if(renewed && url.pathname.endsWith('/gloom')){
        const envelope=request.postDataJSON()
        if(envelope.method==='pollBatch'){
          const {attachmentId,args}=envelope
          if(!interrupted){
            interrupted={attachmentId,...args[0]}
            return route.fulfill({status:409,json:{error:{code:'device_reconnected'}}})
          }
          const retry=args.find(r=>r.id===interrupted.id)
          if(retry&&!resumed)resumed={attachmentId,...retry}
        }
      }
      if(url.pathname.endsWith('/runs') && request.postDataJSON().op==='snapshot'){
        snapshots++
        if(lost)return route.fulfill({status:404,json:{error:{code:'device_not_found'}}})
      }
      if(/\/(chat|chat\/cancel|question|approval)$/.test(url.pathname)){
        changes++
        return route.abort()
      }
      return route.continue({url:url.href})
    })
    const editor=page.locator('[contenteditable=true]:visible').last()
    const history=page.getByText('Mode selector fixture',{exact:false}).first()
    const go=async mount=>{
      const query=scenario==='new'?'':'?session='+encodeURIComponent(sid)
      await page.goto(origin+mount+query,{waitUntil:'domcontentloaded'})
      if(!blocked){
        if(query)await history.waitFor()
        await editor.waitFor()
      }
    }
    const input=async text=>{
      await editor.tap()
      await page.keyboard.insertText(text)
      await page.waitForFunction(value=>Object.values(localStorage).some(item=>item.includes(value)),text)
    }
    if(scenario==='draft'||scenario==='new'){
      const mounts=[[first,'UNSENT_MOUNT_A'],[second,'UNSENT_MOUNT_B'],[admin,'UNSENT_MOUNT_ADMIN']]
      for(const [mount,text] of mounts){
        await go(mount)
        assert.equal((await editor.innerText()).trim(),'','draft from another mount')
        await input(text)
      }
      for(const [mount,text] of mounts){
        await go(mount)
        assert.equal((await editor.innerText()).trim(),text,'restore only this mount')
      }
    }else if(scenario==='focus'){
      await go(first)
      await input('OFFLINE_DRAFT')
      const before=snapshots
      await context.setOffline(true)
      const failed=page.waitForEvent('requestfailed',r=>r.url().endsWith('/workspace/info'))
      await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
      await failed
      await context.setOffline(false)
      await page.waitForResponse(r=>r.url().endsWith('/runs') && r.status()===200)
      assert(snapshots>before)
      assert(await history.isVisible(),'lost active session after failed foreground check')
      assert.equal((await editor.innerText()).trim(),'OFFLINE_DRAFT')
      lost=true
      await page.getByRole('button',{name:'返回 Pocket'}).waitFor()
      assert.equal(await history.count(),0)
      assert.equal(await editor.count(),0)
      await context.setOffline(true)
      await context.setOffline(false)
      assert(await page.getByRole('button',{name:'返回 Pocket'}).isVisible())
    }else{
      blocked=true
      await go(first)
      await page.getByRole('button',{name:'重试',exact:true}).waitFor()
      await context.setOffline(true)
      blocked=false
      await context.setOffline(false)
      await history.waitFor()
      assert.equal(checks,2,'online retries only the initial workspace handshake')
      if(scenario==='renew'){
        renewed=true
        await page.waitForResponse(r=>r.url().endsWith('/gloom')&&r.status()===409)
        await page.waitForResponse(r=>r.url().endsWith('/gloom')&&r.status()===200&&
          r.request().postDataJSON().method==='pollBatch'&&
          r.request().postDataJSON().args.some(row=>row.id===interrupted?.id))
        assert.deepEqual(resumed,interrupted,'same attachment, subscription and applied cursor')
      }
    }
    assert.deepEqual(pageErrors,[])
    assert.equal(changes,0)
    console.log('Pocket local '+scenario+' passed')
  }finally{await context.close()}
}

async function main(){
  const browser=await chromium.launch({headless:true,executablePath:process.env.NATSUM_CHROME ||
    (process.platform==='darwin'?path.join(__dirname,'chrome-mac-fixture.sh'):undefined),
    args:['--disable-background-networking','--no-proxy-server','--disable-breakpad']})
  try{
    const failures=[]
    for(const scenario of ['draft','new','focus','cold','renew']){
      try {await check(browser,scenario)} catch(e) {failures.push(scenario+': '+e.message)}
    }
    if(failures.length)throw Error(failures.join('\n'))
  }finally{await browser.close()}
}
main().catch(e=>{console.error(e.message);process.exitCode=1})
