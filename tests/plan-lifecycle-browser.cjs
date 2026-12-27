// Launch in an isolated workspace with fixtures from test_plan_lifecycle.py.
const { chromium } = require('../frontend/gloom-app/node_modules/playwright-core')
const assert = require('node:assert/strict')
const { origin, sid } = JSON.parse(process.argv[2])

async function main() {
  const browser = await chromium.launch({
    executablePath: process.env.NATSUM_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless: true, args: ['--disable-background-networking','--no-proxy-server','--disable-breakpad']
  })
  const page = await browser.newPage({ viewport: {width:1320,height:900}, locale:'zh-CN', serviceWorkers:'block' })
  const errors = [], chats = []
  const marker = page.getByTestId('v4-composer-plan-marker').first()
  const editor = page.locator('[contenteditable=true]:visible').last()
  const action = () => page.waitForResponse(r=>r.url().endsWith('/modes') && r.request().postDataJSON()?.op==='plan')
  const launch = () => page.waitForResponse(r=>r.url().endsWith('/chat') && r.request().method()==='POST')
  const command = async line=>{
    await editor.click()
    await page.keyboard.insertText(line)
    await page.keyboard.press('Enter')
  }
  const setPlan = async active=>{
    const res = await page.request.post(origin+'/natsum-files/v1/natsum/modes',{
      headers:{Origin:origin,'X-Natsum-Intent':'1'},data:{sessionId:sid,op:'plan',active}
    })
    assert.equal(res.status(),200)
    return (await res.json()).value
  }
  try {
    page.setDefaultTimeout(12000)
    page.on('pageerror', err=>errors.push(String(err)))
    let reject=false, changeDuringSend=false
    await page.route('**/*',async route=>{
      const url = new URL(route.request().url())
      if(url.origin!==origin)return route.abort()
      if(url.pathname.endsWith('/chat')){
        if(changeDuringSend){
          changeDuringSend=false
          await setPlan(false)
        } else chats.push(route.request().postDataJSON())
      }
      if(url.pathname.endsWith('/modes')&&reject&&route.request().postDataJSON().op==='plan'){
        reject=false
        return route.fulfill({status:409,contentType:'application/json',
          json:{error:{code:'stale_mode',message:'计划状态已更新，请重新确认'}}})
      }
      return route.continue()
    })
    await page.goto(origin+'/?session='+sid,{waitUntil:'domcontentloaded'})
    await page.getByText('Plan test fixture',{exact:true}).last().waitFor()
    const permission=page.getByTestId('natsum-composer-tools').first()
    await permission.getByText('仅可查看',{exact:true}).waitFor()
    assert.equal(await marker.count(),0)
    // An independent attachment updates the same session. No input or tab switch should be necessary.
    const remote=await setPlan(true)
    await marker.waitFor()
    const off=action()
    await marker.getByRole('button').click()
    const result=await off
    assert.equal(result.status(),200)
    assert.equal(result.request().postDataJSON().expectedRevision, remote.revision)
    assert.equal((await result.json()).value.plan.active,false)
    await marker.waitFor({state:'hidden'})
    reject=true
    const denied=action()
    await command('/plan preserve-draft-on-conflict')
    assert.equal((await denied).status(),409)
    await page.getByText(/计划状态已更新/).last().waitFor()
    assert.match(await editor.innerText(),/preserve-draft-on-conflict/)
    assert.equal(chats.length,0)
    await editor.click()
    await page.keyboard.press('Meta+a')
    await page.keyboard.press('Backspace')
    // A peer can exit the plan after the switch succeeds but before the prompt reaches /chat.
    changeDuringSend=true
    const conflict=launch()
    await command('/plan race-at-dispatch')
    const conflictResponse=await conflict
    assert.equal(conflictResponse.status(),409)
    assert.equal((await conflictResponse.json()).error.code,'stale_mode')
    await marker.waitFor({state:'hidden'})
    await page.getByText(/会话模式已更新/).last().waitFor()
    assert.match(await editor.innerText(),/race-at-dispatch/)
    await editor.click()
    await page.keyboard.press('Meta+a')
    await page.keyboard.press('Backspace')
    const plan=action(), sent=launch()
    await command('/plan inspect-record')
    const admission=await plan
    const state=(await admission.json()).value
    assert.equal(state.sessionId,sid)
    assert.equal(state.plan.active,true)
    assert.equal(state.permissions.currentValue,'read-only')
    const response=await sent
    assert.equal(response.status(),200)
    assert.equal(chats.length,1)
    assert.equal(chats[0].clientTurn.text,'inspect-record')
    assert.equal(chats[0].modeRevision,state.revision)
    assert.equal(chats[0].sessionId,sid)
    assert.equal(chats[0].executor,'zcode')
    await page.getByText('Plan response fixture',{exact:true}).last().waitFor()
    await marker.getByRole('button').click({trial:true})
    const next=action()
    await command('/plan off')
    assert.equal((await (await next).json()).value.plan.active,false)
    await marker.waitFor({state:'hidden'})
    assert.equal(chats.length,1)
    const toggle=action()
    await command('/plan')
    assert.equal((await (await toggle).json()).value.plan.active,true)
    await marker.getByRole('button').click({trial:true})
    const repeat=action()
    await command('/plan on')
    assert.equal((await (await repeat).json()).value.plan.active,true)
    await marker.getByRole('button').click({trial:true})
    const exit=action()
    await command('/plan')
    assert.equal((await (await exit).json()).value.plan.active,false)
    await marker.waitFor({state:'hidden'})
    assert.equal(chats.length,1)
    const plain=launch()
    await command('do not invoke /plan as a command')
    assert.equal((await plain).status(),200)
    assert.equal(chats[1].clientTurn.text,'do not invoke /plan as a command')
    await page.getByText('Ordinary response fixture',{exact:true}).last().waitFor()
    assert.equal(await marker.count(),0)
    assert.deepEqual(errors,[])
    console.log('plan marker, stale draft, slash submission and permission projection passed')
  } catch(error) {
    const check=await page.request.post(origin+'/natsum-files/v1/natsum/runs',{
      headers:{Origin:origin,'X-Natsum-Intent':'1'},data:{sessionId:sid,op:'snapshot'}
    }).catch(()=>null)
    if(check?.ok()){
      const {value}=await check.json()
      console.error(value.runs.map(({executor,state,error})=>({executor,state,error})))
    }
    if(process.env.NATSUM_PLAN_SCREEN)await page.screenshot({path:process.env.NATSUM_PLAN_SCREEN}).catch(()=>{})
    throw error
  } finally {
    await browser.close()
  }
}

main().catch(error=>{console.error(error);process.exitCode=1})
