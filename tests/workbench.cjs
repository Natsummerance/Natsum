// Run against an isolated, explicitly started QA workspace. Never target a user's workspace.
const { chromium } = require('../frontend/gloom-app/node_modules/playwright-core')
const { mkdirSync, writeFileSync } = require('node:fs')
const { join } = require('node:path')
const assert = require('node:assert/strict')
const origin = process.env.NATSUM_TEST_ORIGIN || 'http://127.0.0.1:5197'
const out = join(__dirname,'../reports/qwen4-browser')
const only = process.argv.slice(2)
mkdirSync(out,{recursive:true})
const facts = {checks:{}, chat:[],responses:[],errors:[], external:[],authCalls:0}
const id='Qwen4-35B-A3B-SC117-UD-Q8_K_XL'
async function run(){
  const info=await fetch(origin+'/natsum-files/v1/workspace/info',{method:'POST',headers:{Origin:origin,'Content-Type':'application/json'},body:'{}'}).then(r=>r.json())
  assert.match(info.value.root,/\/natsum-e2e\.[a-zA-Z0-9]+$/)
  const browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless:true,args:['--disable-background-networking','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']})
  const p=await browser.newPage({viewport:{width:1440,height:900},locale:'zh-CN',serviceWorkers:'block'})
  p.setDefaultTimeout(5200)
  const t=name=>p.getByTestId(name)
  const button=name=>p.getByRole('button',{name,exact:true})
  const shot=async name=>{await p.waitForTimeout(260);await p.screenshot({path:join(out,name+'.png')})}
  async function openDock(id, trigger){
    if(trigger==='natsum-engine')await t(trigger).click()
    else {
      if(!await t('natsum-dock').isVisible())await t('natsum-tools-open').click()
      await t('natsum-dock-open-'+id).click()
    }
    const panel=t('natsum-dock-panel-'+id)
    await panel.waitFor({state:'visible'})
    assert.equal(await t('natsum-dock-tab-'+id).getAttribute('aria-selected'),'true')
    return panel
  }
  async function closeDock(id){
    await t('natsum-dock-close').click()
    await t('natsum-dock-panel-'+id).waitFor({state:'detached'})
  }
  const esc=async()=>{await p.keyboard.press('Escape');await p.waitForTimeout(250)}
  const ready=async()=>{await p.goto(origin,{waitUntil:'domcontentloaded'});await t('sidebar').waitFor();await t('natsum-effort').waitFor();await p.waitForTimeout(320)}
  p.on('pageerror',e=>facts.errors.push((e.stack||e.message).slice(0,375)))
  p.on('console',msg=>{if(msg.type()==='error')facts.errors.push(msg.text().slice(0,175))})
  p.on('response',async r=>{
    if(r.url().endsWith('/natsum/chat'))facts.responses.push({executor:r.headers()['x-natsum-executor'],task:r.headers()['x-natsum-task']})
    if(r.status()<400)return
    const req=r.request(),url=new URL(req.url())
    const data=req.method()==='POST'?req.postDataJSON():undefined
    const op=data?.op??Object.keys(data?.patch??{}).join(',')
    const error=await r.json().catch(()=>null)
    facts.errors.push([url.pathname,r.status(),op,error?.error?.code,error?.error?.message].filter(Boolean).join(' '))
  })
  p.on('request',r=>{
    if(r.url().includes('/auth/'))facts.authCalls++
    if(r.url().endsWith('/natsum/chat')){
      const body=r.postDataJSON()
      facts.chat.push({model:body.model,effort:body.effort,count:body.messages.length,executor:body.executor})
    }
  })
  await p.route('**/*',r=>{
    const u=new URL(r.request().url())
    if(u.origin!==origin){facts.external.push(u.origin);return r.abort()}
    return r.continue()
  })
  async function check(name,fn){
    if(only.length&&!only.includes(name))return
    try{await fn();facts.checks[name]=true;console.log('PASS',name)}
    catch(e){facts.checks[name]=false;console.log('FAIL',name,e.message.slice(0,360));await shot('diagnose-'+name).catch(()=>{});console.log((await p.locator('body').innerText().catch(()=>'')).slice(-490));await ready()}
  }
  try{
    await ready()
    await check('shell',async()=>{
      assert.equal(facts.authCalls,0)
      assert.equal(await t('natsum-effort').textContent(),'xhigh')
      assert.match(await t('natsum-engine').textContent(),/Splash/)
      assert.ok(await t('sidebar').evaluate(e=>e.getBoundingClientRect().bottom<=innerHeight))
      await shot('workspace')
      await openDock('models','natsum-engine')
      await t('natsum-local-models').getByText(/Qwen4-35B-A3B-SC117-UD-Q8_K_XL/).waitFor()
      await shot('models')
      await closeDock('models')
    })
    await check('effort',async()=>{
      await t('chat-model-select-trigger').click()
      const s=t('composer-thought-slider')
      await s.waitFor()
      facts.levels=JSON.parse(await s.getAttribute('data-levels'))
      await shot('effort')
      await s.press('ArrowLeft')
      await p.waitForFunction(()=>document.querySelector('[data-testid=natsum-effort]')?.textContent==='high')
      await s.press('End')
      await p.waitForFunction(()=>document.querySelector('[data-testid=natsum-effort]')?.textContent==='xhigh')
      await esc()
    })
    await check('account',async()=>{
      await t('login-trigger').first().click()
      await t('natsum-account-open').click()
      await p.locator('input[name=username]').waitFor()
      await p.getByText('邀请码注册',{exact:true}).click()
      await p.locator('input[name=invitation_code]').waitFor()
      assert.equal(facts.authCalls,0)
      await esc()
    })
    await check('modes',async()=>{
      const activity=await openDock('activity')
      await activity.getByRole('tab',{name:'模式与轨迹',exact:true}).click()
      await button('开启计划模式').click()
      await button('计划模式已开启，按下关闭').click()
      await p.getByLabel('会话目标',{exact:true}).fill('检查本机会话目标')
      await button('设定目标').click()
      await button('暂停目标').click()
      await button('恢复目标').click()
      await button('暂停目标').waitFor()
      await shot('goal')
      await button('清除目标').click()
      await button('设定目标').waitFor()
      await closeDock('activity')
    })
    await check('settings',async()=>{
      await t('plugin-store-sidebar-open').click()
      const manager=t('natsum-plugin-manager')
      await manager.waitFor()
      const rows=manager.locator('[data-plugin-row]')
      assert.equal(await rows.count(),6)
      await shot('plugins')
      const toggle=manager.locator('[data-plugin-row="ui-trajectory"]').getByRole('switch')
      for(const expected of ['false','true']){
        await toggle.click()
        await p.waitForFunction(val=>document.querySelector('[data-plugin-row="ui-trajectory"] [role="switch"]')?.getAttribute('aria-checked')===val,expected)
      }
      for(const [section,slot] of [['general','shell'],['agentBehavior','agentLoop'],['subagents','subagentLimits'],['modelProvider','local-models']]){
        await p.locator('[data-settings-section-nav='+section+']').click()
        await t(slot==='local-models'?'natsum-local-models':'natsum-settings-'+slot).waitFor()
        if(section==='subagents')await shot('subagents')
      }
      await t('settings-back-button').click()
      await t('sidebar').waitFor()
    })
    await check('display',async()=>{
      await t('plugin-store-sidebar-open').click()
      await p.locator('[data-settings-section-nav=general]').click()
      const display=p.locator('[data-natsum-chat-preferences]')
      const trigger=display.locator('button[aria-haspopup=menu]').first()
      for(const label of ['完全展开','简洁','标准','详细']){
        await trigger.click()
        await p.getByText(label,{exact:true}).filter({visible:true}).last().click()
        await p.waitForFunction(label=>document.querySelector('[data-natsum-chat-preferences] button[aria-haspopup=menu]')?.textContent.trim()===label,label,{timeout:4000})
      }
      await shot('display')
      await p.locator('[data-settings-section-nav=modelProvider]').click()
      await t('route-workflow').click()
      await p.getByRole('option',{name:'ZCode',exact:true}).click()
      await t('route-workflow').getByText('ZCode').waitFor()
      await shot('routing-rules')
      await t('settings-back-button').click()
      await ready()
      await openDock('models','natsum-engine')
      await t('route-workflow').getByText('ZCode').waitFor()
      await closeDock('models')
    })
    await check('terminal',async()=>{
      const dock=await openDock('terminal')
      const panel=dock.locator('[data-natsum-dumps-terminal]')
      await panel.getByRole('button',{name:/新建终端/}).click()
      const input=panel.locator('.xterm-helper-textarea')
      await input.waitFor({state:'attached'})
      await input.focus()
      await p.waitForTimeout(400)
      await p.keyboard.type('cat sample.txt',{delay:14})
      await p.keyboard.press('Enter')
      await p.waitForFunction(()=>document.querySelector('.xterm-rows')?.textContent.includes('校验值为 37。'),undefined,{timeout:4000})
      await shot('terminal')
      await closeDock('terminal')
    })
    await check('files',async()=>{
      const files=await openDock('files')
      await files.getByRole('tab',{name:'文件',exact:true}).click()
      await files.getByRole('button',{name:'sample.txt',exact:true}).click()
      await p.getByText('校验值为 37。',{exact:true}).waitFor()
      await button('加入下一轮').click()
      await button('移除引用').click()
      await closeDock('files')
    })
    await check('workflow',async()=>{
      const dock=await openDock('workflow')
      const panel=dock.getByTestId('natsum-workflow-panel')
      await panel.getByRole('button',{name:'顺序步骤',exact:true}).click()
      await panel.locator('textarea').first().fill('只回复算式的阿拉伯数字结果，17+26 等于多少？')
      await button('添加步骤').click()
      await panel.locator('textarea').nth(1).fill('把上一个答案加 8，只回复阿拉伯数字。')
      await button('开始顺序执行').click()
      await panel.getByText(/顺序工作流已完成|工作流失败|工作流状态未确认/).waitFor({timeout:80000})
      assert.match(await panel.innerText(),/顺序工作流已完成/)
      await shot('workflow')
      await closeDock('workflow')
      await p.getByText('51',{exact:true}).first().waitFor()
      await shot('conversation')
      assert.equal(facts.chat.length,2)
      assert.ok(facts.chat.every(r=>r.model===id&&r.effort==='xhigh'))
      assert.equal(facts.chat[1].count,3)
      assert.ok(facts.responses.every(r=>r.task==='workflow'))
      if(facts.checks.display)assert.deepEqual(facts.responses.map(r=>r.executor),['zcode','zcode'])
    })
    await check('reopen',async()=>{
      await ready()
      const sidebar=t('sidebar')
      const title=sidebar.getByText(/只回复算式的阿拉伯数字结果/).first()
      if(!await title.isVisible()&&await t('virtual-project-toggle').count()) await t('virtual-project-toggle').first().click()
      await title.click()
      await p.getByText('51',{exact:true}).first().waitFor()
      const activity=await openDock('activity')
      await activity.getByRole('tab',{name:'模式与轨迹',exact:true}).click()
      const select=p.getByLabel('轨迹时间轴模式')
      for(const mode of ['duration','time','actual','sequence']){
        await select.selectOption(mode)
        await p.locator('[data-timeline-mode='+mode+']').waitFor()
      }
      await shot('trajectory')
      await closeDock('activity')
    })
    await check('search',async()=>{
      await ready()
      await t('sidebar-search-open').click()
      const dialog=p.getByRole('dialog').last()
      await dialog.locator('input').first().fill('上一个答案加')
      const target=dialog.getByText(/只回复算式的阿拉伯数字结果/).first()
      await target.waitFor()
      await shot('search')
      await target.click()
      await p.getByText('51',{exact:true}).first().waitFor()
    })
    await check('routing',async()=>{
      await t('natsum-executor').click()
      await p.getByRole('option',{name:/Codex CLI/}).click()
      assert.match(await t('natsum-executor').textContent(),/Codex/)
      await t('natsum-executor').click()
      await shot('executors')
      await p.getByRole('option',{name:'自动路由'}).click()
    })
  }finally{
    await browser.close()
    facts.errors=[...new Set(facts.errors)]
    writeFileSync(join(out,'browser'+(only.length?'-'+only.join('-'):'')+'.json'),JSON.stringify(facts,null,2)+'\n')
    console.log(JSON.stringify(facts).slice(0,1150))
    if(facts.external.length||facts.errors.length||Object.values(facts.checks).includes(false))process.exitCode=1
  }
}
run().catch(e=>{console.error(e.message.slice(0,400));process.exitCode=1})
