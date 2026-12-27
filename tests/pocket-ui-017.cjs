// Run via pocket-ui-017.py. Only delay transport on the owned loopback fixture.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('../frontend/gloom-app/node_modules/playwright-core')
const {origin, sid} = JSON.parse(process.argv[2])
assert.equal(new URL(origin).hostname, '127.0.0.1')
assert.equal(new URL(origin).origin, origin)

async function verify(browser, mobile, lateCatalog) {
  const context = await browser.newContext({isMobile:mobile, hasTouch:mobile, locale:'zh-CN', serviceWorkers:'block',
    viewport:mobile ? {width:390, height:844} : {width:1280, height:960}})
  if(mobile) await context.addInitScript(() => {window.__NATSUM_POCKET__=true})
  const page = await context.newPage()
  page.setDefaultTimeout(12000)
  const errors=[]
  page.on('pageerror', error => errors.push(error.name))
  let release
  const gate = new Promise(resolve => {release=resolve})
  try {
    await page.route('**/*', async route => {
      const request=route.request()
      const {origin:target, pathname}=new URL(request.url())
      if(target!==origin || pathname.endsWith('/chat') || pathname.endsWith('/kernels'))return route.abort()
      if(lateCatalog ? pathname.endsWith('/models') :
        pathname.endsWith('/history') && request.postDataJSON().op==='load')await gate
      return route.continue()
    })
    const first=page.waitForResponse(r=>lateCatalog ? r.url().endsWith('/modes') &&
      r.request().postDataJSON().sessionId===sid : r.url().endsWith('/models'))
    await page.goto(origin+'/?session='+encodeURIComponent(sid), {waitUntil:'domcontentloaded'})
    assert.equal((await first).status(),200)
    const executor=page.getByTestId('natsum-executor').first()
    if(lateCatalog)await executor.getByText('Claude Code · SDK',{exact:true}).waitFor()
    release()
    await executor.getByText('Claude Code · SDK',{exact:true}).waitFor()
    await page.getByTestId('chat-model-select-trigger').first().waitFor()
    await page.waitForFunction(()=>document.querySelector('[data-testid=chat-model-select-trigger]')?.getAttribute('aria-label')==='oMLX/Fixture model 高')
    assert.deepEqual(errors,[])
    console.log(mobile?'Pocket':'Desktop', lateCatalog?'history first':'catalog first', 'passed')
  } finally {
    release()
    await context.close()
  }
}
async function verifyAccess(browser, denied) {
  const mount=denied[1]!=='unauthorized' ? '/natsum/devices/'+'a'.repeat(32)+'/' : '/natsum/'
  const context=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,locale:'zh-CN',serviceWorkers:'block'})
  await context.addInitScript(base=>{window.__NATSUM_POCKET__=true;window.__NATSUM_BASE_PATH__=base},mount)
  const page=await context.newPage()
  page.setDefaultTimeout(10000)
  let expired=false, checks=0, stopped=0
  try {
    await page.route('**/*', route=>{
      const request=route.request()
      const url=new URL(request.url())
      if(url.origin!==origin)return route.abort()
      if(url.pathname=== '/natsum/' && request.isNavigationRequest())
        return route.fulfill({status:200,contentType:'text/html',body:'<p>Website entry</p>'})
      if(!url.pathname.startsWith(mount))return route.continue()
      url.pathname=url.pathname.slice(mount.length-1)
      if(url.pathname.endsWith('/chat/cancel'))stopped++
      if(expired&&url.pathname.endsWith('/runs')&&request.postDataJSON().op==='snapshot'){
        checks++
        const [status,code]=checks===1 ? [503,'dsh_unavailable'] : denied
        return route.fulfill({status,json:{error:{code,message:'Isolated relay response'}}})
      }
      return route.continue({url:url.href})
    })
    await page.goto(origin+'/?session='+encodeURIComponent(sid),{waitUntil:'domcontentloaded'})
    const content=page.getByText('Mode selector fixture',{exact:false}).first()
    await content.waitFor()
    const transient=page.waitForResponse(r=>r.url().endsWith('/runs')&&r.status()===503)
    expired=true
    await transient
    assert(await content.isVisible())
    const back=page.getByRole('button',{name:'返回 Pocket'})
    await back.waitFor()
    assert.equal(await content.count(),0)
    assert.equal(await page.getByTestId('natsum-executor').count(),0)
    assert.equal(checks,2)
    await back.tap()
    await page.getByText('Website entry').waitFor()
    assert.equal(page.url(),origin+'/natsum/')
    assert.equal(stopped,0)
    console.log(denied[1], 'detached after transient recovery')
  } finally {await context.close()}
}
async function main(){
  const browser=await chromium.launch({headless:true, executablePath:process.env.NATSUM_CHROME ||
    (process.platform==='darwin' ? path.join(__dirname,'chrome-mac-fixture.sh') : undefined),
    args:['--disable-background-networking','--no-proxy-server','--disable-breakpad']})
  try {
    for(const mobile of [true,false])for(const lateCatalog of [true,false])await verify(browser,mobile,lateCatalog)
    for(const denied of [[403,'remote_owner_mismatch'], [409,'device_revoked'], [403,'account_disabled'],
      [401,'unauthorized'], [409,'device_disabled'], [401,'device_session_expired'], [403,'device_owner_mismatch'],
      [404,'device_not_found'], [403,'forbidden']])await verifyAccess(browser,denied)
  } finally {await browser.close()}
}
main().catch(error=>{console.error(error.message);process.exitCode=1})
