// Click the real answer rendered against the opt-in, isolated local service.
const {chromium} = require('../frontend/gloom-app/node_modules/playwright-core')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')

async function run() {
  const {origin,session,expected=[],expectBound,watch,phase} = JSON.parse(fs.readFileSync(0,'utf8'))
  assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/)
  assert.match(session,/^[a-f0-9]{32}$/)
  assert(watch || expected.length >= 2)
  const browser = await chromium.launch({
    executablePath: process.platform === 'darwin' ? path.join(__dirname,'chrome-mac-fixture.sh') : process.env.NATSUM_CHROME,
    headless:true, args:['--disable-background-networking','--no-proxy-server','--disable-crashpad-for-testing','--disable-breakpad']
  })
  try {
    const context = await browser.newContext({viewport:{width:1440,height:900},locale:'zh-CN',serviceWorkers:'block'})
    const page = await context.newPage()
    page.setDefaultTimeout(15000)
    const failures=[]
    page.on('pageerror',error=>failures.push(error.name))
    await page.route('**/*',route=>new URL(route.request().url()).origin===origin ? route.continue() : route.abort())
    const changes=[]
    if(watch)page.on('response',async response=>{
      if(!response.url().endsWith('/knowledge') || !response.ok())return
      const body=response.request().postDataJSON()
      if(body?.op!=='selection' || body.sessionId!==session)return
      const reply=await response.json().catch(()=>null)
      if(reply && 'value' in reply)changes.push(Boolean(reply.value))
    })
    await page.goto(origin+'/?session='+session,{waitUntil:'domcontentloaded'})
    const skip=page.getByText('跳过',{exact:true}).first()
    const dialog=page.getByTestId('knowledge-dialog')
    if(watch){
      const plus=page.locator('[data-composer-action-menu] button:visible').first()
      for(let i=0;i<3;i++){
        await skip.or(plus).first().waitFor()
        if(!await skip.isVisible())break
        await skip.click()
        await skip.waitFor({state:'hidden',timeout:1500}).catch(()=>{})
      }
      // Observe the real session without refreshing, switching tabs or mutating it.
      await plus.waitFor()
      const deadline=Date.now()+1200000
      while(!changes.includes(true) && Date.now()<deadline)await page.waitForTimeout(300)
      assert.equal(changes[0],false,'The live session should begin with an empty selection')
      assert.equal(changes.at(-1),true,'No automatic selection refresh after collection')
    }
    for (const {cid,probe} of expected) {
      assert.match(cid,/^[a-f0-9]{24}$/)
      const link=page.locator('a[href="#natsum-source-'+cid+'"]:visible').last()
      for(let i=0;i<3;i++) {
        await skip.or(link).first().waitFor()
        if(!await skip.isVisible()) break
        await skip.click()
        await skip.waitFor({state:'hidden',timeout:1500}).catch(()=>{})
      }
      await link.click()
      const focused=dialog.locator('[data-testid="knowledge-passage"][aria-current="true"]')
      await focused.waitFor()
      const landed=(await focused.innerText()).replace(/\s+/g,' ')
      assert(landed.includes(probe),'The clicked citation did not open the cited passage')
      assert(!page.url().includes('#natsum-source-'))
      await page.keyboard.press('Escape')
      await dialog.waitFor({state:'hidden'})
    }
    let checked
    if(typeof expectBound==='boolean'){
      await page.locator('[data-composer-action-menu] button:visible').first().click()
      const item=page.getByTestId('chat-composer-session-action-knowledge').first()
      await item.waitFor()
      checked=await item.evaluate(el=>el.nextElementSibling?.tagName.toLowerCase()==='svg')
      assert.equal(checked,expectBound,'The menu must distinguish a bound library from a one-turn name')
      await page.keyboard.press('Escape')
    }
    assert.deepEqual(failures,[])
    console.log(JSON.stringify(watch?
      {phase:'binding',empty_to_selected:true,menu_checked:checked,errors:failures}:
      {phase:phase==='transfer_renderer'?phase:'renderer',verified_clicks:expected.length,menu_checked:checked,errors:failures}))
  } finally {
    await browser.close()
  }
}
run().catch(error=>{console.error(error);process.exitCode=1})
