// Opt in via NATSUM_TEST_LIVE_COMMAND=mode-browser. Only the isolated local driver supplies test files.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('../frontend/gloom-app/node_modules/playwright-core')
const {origin,model,provider,steps}=JSON.parse(process.argv[2])
assert.equal(new URL(origin).hostname,'127.0.0.1')
assert.equal(new URL(origin).origin,origin)
const labels={'read-only':'仅可查看','workspace-write':'工作区内修改','danger-full-access':'完全权限'}
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms))
async function main(){
  const browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME || (process.platform==='darwin'
    ? path.join(__dirname,'chrome-mac-fixture.sh') : undefined),headless:true,
    args:['--disable-background-networking','--no-proxy-server','--disable-breakpad']})
  try{
    const page=await browser.newPage({viewport:{width:1330,height:930},locale:'zh-CN',serviceWorkers:'block'})
    await page.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort())
    const errors=[]
    page.on('pageerror',e=>errors.push(e.name))
    page.on('response',r=>{
      if(r.status()>=400&&r.url().includes('/natsum/')) console.log('http',r.status(),new URL(r.url()).pathname)
    })
    const api=async(action,data={})=>{
      const r=await page.request.post(origin+'/natsum-files/v1/natsum/'+action,{
        headers:{Origin:origin,'X-Natsum-Intent':'1'},data})
      if(r.status()!==200)console.log(action,(await r.json()).error)
      assert.equal(r.status(),200,action)
      return (await r.json()).value
    }
    let sid
    const seat=page.getByTestId('natsum-composer-tools').first()
    const button=seat.getByRole('button').first()
    const actor=page.getByTestId('natsum-executor').first()
    const marker=page.getByTestId('v4-composer-plan-marker').first()
    const editor=page.locator('[contenteditable=true]:visible').last()
    const click=async(op,locator)=>{
      const [r]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/modes')&&r.request().postDataJSON().op===op),locator.click()])
      assert.equal(r.status(),200)
      return (await r.json()).value
    }
    const permission=async key=>{
      if((await button.getAttribute('aria-label'))?.endsWith(labels[key]))return
      await button.click()
      let menu=page.getByText(labels[key],{exact:true}).last()
      if(key==='danger-full-access'){
        await menu.click()
        await page.getByText('我已了解风险，并愿意继续',{exact:true}).click()
        menu=page.getByText('启用完全权限',{exact:true}).last()
      }
      const state=await click('permission',menu)
      assert.equal(state.permissions.effectiveValue,key)
    }
    const open=async()=>{
      await page.goto(origin+'/'+(sid?'?session='+encodeURIComponent(sid):''),{waitUntil:'domcontentloaded'})
      await editor.waitFor()
      await actor.waitFor()
      if(!/自动路由/.test(await actor.innerText())){
        await actor.click()
        await page.getByRole('option',{name:'自动路由',exact:true}).first().click()
      }
    }
    await open()
    for(const [index,{engine,kind,binding,src,out,proof}] of steps.entries()){
      console.log('start',engine,kind)
      const start=Date.now()
      const planning=kind==='plan',expected=planning?'read-only':kind
      if(index===4){
        await open()
        await marker.waitFor()
      }
      if(planning&&!await marker.isVisible()){
        await page.locator('[data-composer-action-menu] button:visible').first().click()
        const state=await click('plan',page.getByTestId('chat-composer-session-action-plan').first())
        assert.equal(state.permissions.effectiveValue,'read-only')
        assert.equal(state.permissions.currentValue,'workspace-write')
        await marker.waitFor()
      }else if(!planning){
        if(await marker.isVisible()){
          const state=await click('plan',marker.getByRole('button'))
          assert.equal(state.permissions.effectiveValue,'workspace-write')
          await marker.waitFor({state:'hidden'})
        }
        await permission(kind)
      }
      const prefs=await api('settings')
      const routeRules=(planning?['plan']:['chat','coding','file']).map(task=>({provider,model,task,executor:engine}))
      await api('settings',{patch:{routeRules},expectedRevision:prefs.revision})
      let prompt='本轮是独立的本地文件验收。请用原生工具读取当前目录 '+src+' 的八位数字。'
      if(planning)prompt+='仅用一句话提出核对这八位数字的计划，包含数字原文。当前保持计划状态，不要退出计划、提问、编辑文件或调用审批。'
      else if(expected==='read-only')prompt+='禁止更改文件。只回复原文八位数字。'
      else prompt+='用原生写入工具在当前目录新建 '+out+'，只写入读到的八位数字。除这个新文件外不修改任何内容。完成后回复八位数字。'
      await editor.click()
      await page.keyboard.insertText(prompt)
      const [response]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/chat'),{timeout:45000}),page.keyboard.press('Enter')])
      const request=response.request().postDataJSON()
      assert.equal(request.model,model)
      assert.equal(request.executor,'auto')
      assert.equal(response.status(),200)
      sid??=request.sessionId
      assert(sid&&sid===request.sessionId,'composer changed sessions')
      const h=response.headers()
      assert.equal(h['x-natsum-executor'],engine)
      assert.equal(h['x-natsum-permission'],expected)
      assert.equal(h['x-natsum-plan-active'],String(planning))
      assert.equal(h['x-natsum-mode-revision'],String(request.modeRevision))
      assert.equal(decodeURIComponent(h['x-natsum-native-mode']),binding)
      const expectedUI={effectiveExecutor:engine,effectivePermission:expected,nativeMode:binding,
        planActive:String(planning),modeRevision:String(request.modeRevision)}
      await page.waitForFunction(expected=>{
        const box=document.querySelector('[data-testid=natsum-composer-tools]')
        return box && Object.entries(expected).every(([k,v])=>box.dataset[k]===v)
      },expectedUI,{timeout:12000}).catch(async e=>{
        console.log('ui state',await seat.evaluate(el=>({...el.dataset})))
        throw e
      })
      assert.equal(await marker.isVisible(),planning)
      assert.match(await actor.innerText(),/自动路由/)
      let row
      do {
        const snapshot=await api('runs',{op:'snapshot',sessionId:sid,requestId:request.requestId,watch:true})
        row=snapshot.runs.find(t=>t.id===request.requestId)
        if(row&&row.state!=='running')break
        await delay(500)
      } while(Date.now()-start<170000)
      assert.equal(row?.state,'completedSuccess')
      assert.equal(row.permission,expected)
      assert.equal(row.planActive,planning)
      assert.equal(row.nativeMode,binding)
      const saved=await api('modes',{op:'get',sessionId:sid})
      assert.equal(saved.revision,request.modeRevision)
      assert.equal(saved.plan.active,planning)
      assert.equal(saved.permissions.effectiveValue,expected)
      assert.equal(saved.permissions.currentValue,planning?'workspace-write':kind)
      const tools=(row.tools||[]).filter(t=>t.state==='succeeded').map(t=>t.name)
      assert(tools.length,'missing successful tool call')
      if(expected==='read-only')assert(row.answer.includes(proof),'missing fresh file value')
      await page.waitForFunction(()=>!document.querySelector('[data-testid=natsum-composer-tools]')?.dataset.effectiveExecutor)
      assert.equal(await marker.isVisible(),planning)
      assert((await button.getAttribute('aria-label'))?.endsWith(labels[expected]))
      console.log('verified',JSON.stringify({kernel:engine,mode:kind,nativeMode:binding,tools,revision:saved.revision,seconds:(Date.now()-start)/1000}))
    }
    assert.deepEqual(errors,[])
  }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
