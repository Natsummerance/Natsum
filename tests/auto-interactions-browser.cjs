const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core')
const assert=require('node:assert/strict')
const path=require('node:path')
const fs=require('node:fs')
const {origin,rules,report}=JSON.parse(process.argv[2])

async function main(){
  const browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless:true,args:['--disable-background-networking','--no-proxy-server','--disable-crashpad-for-testing','--disable-breakpad']})
  const context=await browser.newContext({viewport:{width:1280,height:880},locale:'zh-CN',serviceWorkers:'block'})
  const page=await context.newPage()
  const ids=[],answers=[],errors=[],tokens=new Set()
  let sid
  const capture=async label=>{
    if(!report)return
    fs.mkdirSync(report,{recursive:true})
    await page.screenshot({path:path.join(report,'auto-'+label+'.png'),timeout:2000}).catch(()=>{})
  }
  const option=p=>p.locator('[data-elicitation-dialog-card]:visible').first().getByRole('option').filter({hasText:'ChoiceA'})
  const controls=p=>p.getByTestId('natsum-session-controls').last()
  const completed=(p,i)=>p.getByText('route-'+i+'-complete',{exact:true}).last().waitFor()
  try{
    context.setDefaultTimeout(22000)
    context.on('weberror',e=>errors.push(e.error().message))
    await context.route('**/*',route=>{
      const u=new URL(route.request().url())
      if(u.origin!==origin)return route.abort()
      if(u.pathname.endsWith('/question')){
        const {requestId,id}=route.request().postDataJSON()
        answers.push(requestId)
        tokens.add(id)
      }
      return route.continue()
    })
    await page.addInitScript(()=>{
      const probe=window.autoProbe={cards:0}
      new MutationObserver(records=>{
        for(const rec of records)for(const node of rec.addedNodes)
          if(node instanceof Element&&(node.matches('[data-elicitation-dialog-card]')||node.querySelector('[data-elicitation-dialog-card]')))probe.cards++
      }).observe(document,{childList:true,subtree:true})
    })
    await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
    for(const [i,[,kernel,text]] of rules.entries()){
      const input=page.locator('[contenteditable=true]:visible').last()
      await input.click()
      await page.keyboard.insertText(text)
      const reply=page.waitForResponse(r=>r.url().endsWith('/chat'))
      await page.keyboard.press('Enter')
      const response=await reply
      assert.equal(response.status(),200)
      const params=response.request().postDataJSON()
      sid??=params.sessionId
      assert.equal(params.sessionId,sid)
      assert.equal(params.executor,'auto')
      assert.equal(response.headers()['x-natsum-executor'],kernel)
      ids.push(params.requestId)
      await option(page).waitFor()
      const attention=page.getByText('等待确认',{exact:true}).filter({visible:true}).first()
      await attention.waitFor({timeout:6000})
      // Multiple owner snapshots while the CLI reannounces the same interaction.
      for(let k=0;k<(i===0?3:1);k++){
        const r=await page.waitForResponse(r=>r.url().endsWith('/runs')&&r.request().postDataJSON()?.op==='snapshot'&&r.request().postDataJSON()?.requestId===params.requestId)
        const snapshot=(await r.json()).value
        assert.equal(snapshot.pendingQuestions.length,1)
      }
      await capture(kernel)
      const current=i===1?await context.newPage():page
      if(current!==page){
        await current.goto(origin+'/?session='+sid,{waitUntil:'domcontentloaded'})
        await current.bringToFront()
        await option(current).waitFor()
      }
      const answer=current.waitForResponse(r=>r.url().endsWith('/question'))
      await option(current).click()
      assert((await answer).ok())
      if(i===0){
        await page.waitForFunction(()=>window.autoProbe.cards===2)
        const again=page.waitForResponse(r=>r.url().endsWith('/question'))
        await option(page).click()
        assert((await again).ok())
      }
      if(current!==page){
        await completed(current,i)
        await page.bringToFront()
        await current.close()
      }
      await completed(page,i)
      await option(page).waitFor({state:'hidden',timeout:4500})
      await page.getByTestId('v4-stop').filter({visible:true}).last().waitFor({state:'hidden'})
      await attention.waitFor({state:'hidden',timeout:6000})
      assert.equal(await page.evaluate(()=>window.autoProbe.cards),i+2)
      assert.deepEqual(answers,[ids[0],...ids])
      assert.equal(tokens.size,answers.length)
      assert.equal(await controls(page).getAttribute('data-effective-executor'),null)
    }
    await capture('complete')
    assert.deepEqual(errors,[])
    console.log(JSON.stringify({sid,ids}))
  }catch(e){
    await capture('failure')
    console.error('submitted',ids.length,'answers',answers.length,'errors',errors,'mounted',await page.evaluate(()=>window.autoProbe.cards))
    throw e
  }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
