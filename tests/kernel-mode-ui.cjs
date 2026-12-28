const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core')
const assert=require('node:assert/strict')
const {origin,sid}=JSON.parse(process.argv[2])

async function main(){
  const browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless:true,args:['--disable-background-networking','--no-proxy-server','--disable-breakpad']})
  const page=await browser.newPage({viewport:{width:1330,height:930},locale:'zh-CN',serviceWorkers:'block'})
  const actor=page.getByTestId('natsum-executor').first()
  const permission=page.getByTestId('natsum-composer-tools').getByRole('button').first()
  const plus=page.getByTestId('chat-attachment-button').first()
  const plan=page.getByTestId('chat-composer-session-action-plan')
  const marker=page.getByTestId('v4-composer-plan-marker').first()
  const editor=page.locator('[contenteditable=true]:visible').last()
  const errors=[],launches=[]
  let conflict=false
  const mode=async(body={op:'get'})=>{
    const result=await page.request.post(origin+'/natsum-files/v1/natsum/modes',{
      headers:{Origin:origin,'X-Natsum-Intent':'1'},data:{sessionId:sid,...body}})
    assert.equal(result.status(),200)
    return (await result.json()).value
  }
  const reply=op=>page.waitForResponse(r=>r.url().endsWith('/modes') && r.request().postDataJSON()?.op===op)
  const choose=async name=>{
    await actor.click()
    await page.getByRole('option',{name}).first().click()
  }
  const pick=async label=>{
    await permission.click()
    await page.getByText(label,{exact:true}).last().click()
  }
  async function enter(executor){
    await plus.click()
    const request=reply('plan')
    await plan.click()
    const response=await request
    assert.equal(response.status(),200)
    assert.equal(response.request().postDataJSON().executor,executor)
    await marker.waitFor()
    assert.equal((await permission.innerText()).trim(),'仅可查看')
    assert(await permission.isDisabled())
  }
  const hidden=async()=>{
    await plus.click()
    assert(!await plan.isVisible())
    await page.keyboard.press('Escape')
    assert(!await marker.isVisible())
  }
  const taskMenu=async supportsPlan=>{
    const trigger=page.getByTestId("chat-mode-select-trigger").last()
    await trigger.waitFor()
    assert.match(await trigger.textContent(),/仅可查看/)
    await trigger.click()
    const labels=await page.getByRole("option").allTextContents()
    for(const title of ["仅可查看","工作区内修改","完全权限"])assert(labels.some(label=>label.trim()===title),labels)
    assert.equal(labels.some(label=>label.trim()==="计划模式"),supportsPlan)
    await page.keyboard.press('Escape')
  }
  try{
    page.setDefaultTimeout(7500)
    page.on('pageerror',e=>errors.push(e.message.slice(0,100)))
    await page.route('**/*',async route=>{
      const req=route.request(),url=new URL(req.url())
      if(url.origin!==origin)return route.abort()
      if(url.pathname.endsWith('/chat')){launches.push(url.pathname);return route.abort()}
      if(conflict&&url.pathname.endsWith('/modes')&&req.postDataJSON()?.op==='exitPlanReadOnly'){
        conflict=false
        await mode({op:'team',enabled:false})
      }
      return route.continue()
    })
    await page.goto(origin+'/?session='+sid,{waitUntil:'domcontentloaded'})
    await page.getByText('Mode selector fixture',{exact:true}).last().waitFor()
    // Historical turns without a recorded grant remain read-only. A newly
    // created session in the same live host starts with workspace edits.
    assert.equal((await mode({op:'get',sessionId:sid+'-new'})).permissions.currentValue,'workspace-write')
    await permission.getByText('仅可查看',{exact:true}).waitFor()
    const permissionBar=page.getByTestId('natsum-composer-tools')
    assert.equal(await permissionBar.getAttribute('data-native-mode'),'default + ask')
    const write=reply('permission')
    await pick('工作区内修改')
    assert.equal((await write).status(),200)
    await page.locator('[data-testid=natsum-composer-tools][data-native-mode="acceptEdits + 工作区限制"]').waitFor()
    await enter('claude')
    assert.equal((await mode()).permissions.currentValue,'workspace-write')
    await marker.getByRole('button').click()
    await permission.getByText('工作区内修改',{exact:true}).waitFor()
    await pick('完全权限')
    const confirm=page.getByText('启用完全权限',{exact:true}).last()
    assert(await confirm.isDisabled())
    await page.getByText('我已了解风险，并愿意继续',{exact:true}).click()
    const granted=reply('permission')
    await confirm.click()
    assert.equal((await granted).status(),200)
    await enter('claude')
    await choose(/Codex/)
    await actor.getByText(/Codex/).waitFor()
    assert(await marker.isVisible())
    conflict=true
    const stale=reply('exitPlanReadOnly')
    await choose(/^Pi\b/i)
    assert.equal((await stale).status(),409)
    assert.match(await actor.innerText(),/Codex/)
    assert(await marker.isVisible())
    const switched=reply('exitPlanReadOnly')
    await choose(/^Pi\b/i)
    const narrowed=(await (await switched).json()).value
    assert.equal(narrowed.permissions.currentValue,'read-only')
    assert.equal(narrowed.plan.active,false)
    await actor.getByText(/^Pi\b/i).waitFor()
    await page.locator('[data-testid=natsum-composer-tools][data-native-mode="tool_call + approval"]').waitFor()
    await hidden()
    await editor.click()
    await page.keyboard.insertText('/plan should stay here')
    await page.keyboard.press('Enter')
    await page.getByText(/不支持计划/).last().waitFor()
    assert.match(await editor.innerText(),/should stay here/)
    assert.equal((await mode()).plan.active,false)
    await page.keyboard.press('Meta+a')
    await page.keyboard.press('Backspace')
    await choose(/模型自主选择/)
    await enter("model")
    const peer=await mode({op:"plan",active:false})
    await marker.waitFor({state:"hidden"})
    assert.equal(peer.permissions.currentValue,"read-only")
    for(const active of [true,false,true,false]){
      const sent=reply("plan")
      await editor.click()
      await page.keyboard.insertText(active?"/plan on":"/plan off")
      await page.keyboard.press("Enter")
      const response=await sent
      if(active)assert.equal(response.request().postDataJSON().executor,"model")
      assert.equal((await response.json()).value.plan.active,active)
      await marker.waitFor({state:active?"visible":"hidden"})
    }
    await choose(/自动路由/)
    await enter('auto')
    await choose(/DSH|DeepSeek/i)
    const preset = page.getByTestId('natsum-preset-control')
    await preset.getByText('标准模式',{exact:true}).click()
    const changed=reply('preset')
    await page.getByText('极简模式',{exact:true}).last().click()
    const minimal=(await (await changed).json()).value
    assert.equal(minimal.preset,'minimal')
    assert.equal(minimal.plan.active,false)
    await hidden()
    await choose(/^Pi\b/i)
    await page.getByText("自动化",{exact:true}).first().click()
    await page.getByTestId("offpeak-tab").or(page.getByTestId("offpeak-create-button")).first().waitFor()
    if(!await page.getByTestId("offpeak-create-button").isVisible())
      await page.getByTestId("offpeak-tab").getByRole("button").last().click()
    await page.getByTestId("offpeak-create-button").click()
    await taskMenu(false)
    await page.getByText("自动化",{exact:true}).last().click()
    await page.getByTestId('automation-create-manually').first().click()
    await taskMenu(true)
    assert.deepEqual(launches,[])
    assert.deepEqual(errors,[])
    console.log('Native permission, full confirmation, plan, CAS, Pi, Auto, DSH minimal and both task menus passed')
  }catch(error){
    console.error((await page.locator('body').innerText()).slice(-400))
    throw error
  }finally{await browser.close()}
}
main().catch(err=>{console.error(err);process.exitCode=1})
