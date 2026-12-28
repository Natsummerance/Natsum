const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core')
const assert=require('node:assert/strict')
const {origin}=JSON.parse(process.argv[2])

async function main(){
  const browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless:true,args:['--disable-background-networking','--no-proxy-server','--disable-breakpad']})
  const page=await browser.newPage({viewport:{width:1320,height:900},locale:'zh-CN',serviceWorkers:'block'})
  const input=page.locator('[contenteditable=true]:visible').last()
  const menu=page.locator('[data-composer-action-menu] button:visible').first()
  const marker=page.getByTestId('v4-composer-plan-marker').first()
  const option=page.getByTestId('chat-composer-session-action-plan').first()
  const executor=page.getByTestId('natsum-executor')
  const errors=[]
  let sid
  const rpc=async(api,body)=>{
    const response=await page.request.post(origin+'/natsum-files/v1/natsum/'+api,{
      headers:{Origin:origin,'X-Natsum-Intent':'1'},data:{sessionId:sid,...body}})
    const result=await response.json()
    assert.equal(response.status(),200,result.error?.code)
    return result.value
  }
  const send=async(text,expected)=>{
    await input.click()
    await page.keyboard.insertText(text)
    const reply=page.waitForResponse(r=>r.url().endsWith('/chat'))
    await page.keyboard.press('Enter')
    const response=await reply,body=response.request().postDataJSON()
    assert.equal(response.status(),200)
    sid??=body.sessionId
    assert.equal(body.sessionId,sid)
    assert.equal(body.executor,'auto')
    assert.equal(response.headers()['x-natsum-executor'],expected)
  }
  const complete=async label=>{
    await page.getByText('done '+label,{exact:true}).last().waitFor()
    await page.getByTestId('v4-stop').waitFor({state:'hidden'})
    await executor.click({trial:true})
    assert.match(await executor.innerText(),/自动路由/)
  }
  try{
    page.setDefaultTimeout(15000)
    page.on('pageerror',err=>errors.push(err.name))
    page.on('console',entry=>{
      if(/Session restoration failed|unreachable variant in session projections/.test(entry.text()))errors.push('DSH session restoration')
    })
    await page.route('**/*',route=>new URL(route.request().url()).origin===origin?route.continue():route.abort())
    await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
    await input.waitFor()
    await menu.click()
    await option.click()
    await marker.getByRole('button').click({trial:true})
    await send('AUTO-FIRST','zcode')
    const review=page.locator('[data-elicitation-dialog-card]:visible').first()
    await review.getByRole('heading',{name:'Automatic fixture'}).waitFor()
    await review.getByText('实施计划',{exact:true}).waitFor()
    assert.equal(await review.getByText('需要权限',{exact:true}).count(),0)
    assert.equal(await review.getByRole('button',{name:/上一题|下一题/}).count(),0)
    assert(await review.getByRole('button',{name:'提交',exact:true}).isDisabled())
    assert.match(await review.innerText(),/退出计划模式并开始实施/)
    assert.equal(await review.getByRole('option').count(),2)
    const mode=await rpc('modes',{op:'get'})
    assert.equal(mode.plan.active,true)
    assert.equal(mode.permissions.currentValue,'workspace-write')
    const queue=await rpc('runs',{op:'enqueue',item:{requestId:'queued-plan',text:'AUTO-QUEUED',executor:'auto',
      model:'fixture-model',provider:'oMLX',effort:'high',expectedModeRevision:mode.revision}})
    assert.equal(queue.items.at(-1).planEnabled,true)
    // ZCode retransmits unanswered reverse RPCs after 1 and 2 seconds.
    await page.waitForTimeout(4200)
    assert.equal((await rpc('runs',{op:'snapshot'})).pendingQuestions.length,1)
    await review.getByRole('option').first().click()
    await review.waitFor({state:'hidden'})
    await complete('AUTO-QUEUED')
    await marker.waitFor({state:'hidden'})
    assert.equal((await rpc('modes',{op:'get'})).plan.active,false)
    await send('AUTO-ORDINARY','pi')
    await complete('AUTO-ORDINARY')
    await menu.click()
    await option.waitFor()
    await page.keyboard.press('Escape')
    await send('AUTO-IMPLEMENT python','zcode')
    await complete('AUTO-IMPLEMENT')
    await page.goto(origin+'/?session='+sid,{waitUntil:'domcontentloaded'})
    await complete('AUTO-IMPLEMENT')
    await menu.click()
    await option.waitFor()
    assert.equal(await marker.count(),0)
    assert.deepEqual(errors,[])
    console.log(JSON.stringify({sid}))
  }catch(error){
    if(process.env.NATSUM_PLAN_SCREEN)await page.screenshot({path:process.env.NATSUM_PLAN_SCREEN}).catch(()=>{})
    if(sid){
      const state=await rpc('runs',{op:'snapshot'})
      console.error(state.runs.map(({executor,state,error})=>({executor,state,error})))
    }
    throw error
  }finally{await browser.close()}
}
main().catch(err=>{console.error(err);process.exitCode=1})

