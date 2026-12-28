// Opt-in packaged macOS acceptance. All app data, Chromium storage and files are new.
// No user accounts or conversation history, no new installs, no model requests by default.
const { _electron } = require('../frontend/gloom-app/node_modules/playwright-core')
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const net = require('node:net')
const {setTimeout:delay} = require('node:timers/promises')
const {createHash, randomInt} = require('node:crypto')
const dataFor = home => path.join(home, 'Library/Application Support/Natsum')
const json = async file => JSON.parse(await fs.readFile(file,'utf8'))
const names = {dsh:/DSH|DeepSeek/i,claude:/Claude/i,loop:/^Loop\b/i,zcode:/ZCode/i,pi:/^Pi\b/i,opencode:/OpenCode/i,codex:/Codex/i}
const out = process.env.NATSUM_PRODUCT_REPORT
const appPath = path.resolve(process.argv[2] || '/Applications/Natsum.app')
async function freePort(){
  const server=net.createServer()
  await new Promise((resolve,reject)=>server.once('error',reject).listen(0,'127.0.0.1',resolve))
  const {port}=server.address()
  await new Promise(resolve=>server.close(resolve))
  return port
}
async function alive(pid){
  if(!pid)return false
  try{process.kill(pid,0);return true}catch(e){if(e.code!=='ESRCH')throw e;return false}
}
// Exercise the unmodified Gloom fixture through its real composer.status item.
async function checkSessionWrites(page,call,data,checks,personal){
  const slot=page.locator('[data-extension-item="e2e-ext-writes@inline/run"]').first()
  await slot.waitFor({timeout:20000})
  const folder=path.join(personal,'features/.gloom/v2/logs')
  let seq=0
  async function step(ops){
    seq++
    await fs.writeFile(path.join(data,'e2e-ext-writes-step.json'),JSON.stringify({seq,ops}),{mode:0o600})
    await slot.click({timeout:10000})
    const end=Date.now()+50000
    let lines=[]
    do{
      await delay(240)
      const names=(await fs.readdir(folder).catch(()=>[])).filter(n=>n.endsWith('.log'))
      lines=(await Promise.all(names.map(n=>fs.readFile(path.join(folder,n),'utf8')))).join('\n').split('\n')
    }while(!lines.some(row=>row.includes('E2E_WRITES_DONE seq='+seq))&&Date.now()<end)
    assert(lines.some(row=>row.includes('E2E_WRITES_DONE seq='+seq)),'no plugin result for '+seq)
    return ops.map(({name,subscribeRows,openImmediately},i)=>{
      const tag='seq='+seq+' index='+i+' op='+name
      const row=lines.find(item=>item.includes('E2E_WRITES_RESULT '+tag))
      assert(row?.includes(' ok='),name+' '+row?.split(' error=')[1])
      if(openImmediately)assert(lines.some(item=>item.includes('E2E_WRITES_OPEN '+tag+' status=opened')),'open immediately after create')
      if(subscribeRows)assert(lines.some(item=>item.includes('E2E_WRITES_ROWS '+tag)&&item.includes('kind=reset')),'initial session rows')
      return JSON.parse(row.slice(row.indexOf(' ok=')+4))
    })
  }
  const [scope]=await step([{name:'listProjects',input:{}}])
  const project=scope.projects[0]?.project
  assert(project?.projectId)
  checks.push('composer.status extension lists original projects')
  console.log('writes projection ready')
  if(process.env.NATSUM_PRODUCT_WRITE_LIVE!=='1')return
  const selected=(await call('natsum/models')).models.find(row=>row.provider==='oMLX'&&row.loaded)
  assert(selected,'need a resident local model')
  const config=await call('natsum/settings')
  const routeRules=['coding','office','arithmetic','chat','plan','goal','file','workflow'].map(task=>({
    task,provider:selected.provider,model:selected.id,executor:'pi',
  }))
  // Unsupported plans must not be admitted by any path, including an
  // extension writing a complete route table. A rejected write is atomic.
  await assert.rejects(call('natsum/settings',{expectedRevision:config.revision,patch:{routeRules}}),
    error=>error.actual===400&&error.message.includes('natsum/settings'))
  routeRules.find(row=>row.task==='plan').executor='zcode'
  await call('natsum/settings',{expectedRevision:config.revision,patch:{routeRules}})
  checks.push('Pi plan rejected, native plan rule saved at the same revision')
  const model=selected.provider+'/'+selected.id+(selected.defaultEffort?'$'+selected.defaultEffort:'')
  const marker=String(randomInt(10000000,99999999))
  const create={name:'createSession',input:{project,prompt:'请记住数字 '+marker+'。只回复这个数字。不要使用工具。',requestId:'mac-write-1',model}}
  const [first,again]=await step([{...create,subscribeRows:true,openImmediately:true},create])
  assert.equal(first.creation,'created')
  assert.equal(first.firstInput,'accepted')
  const sessionId=first.session.sessionId
  assert.equal(again.session.sessionId,sessionId)
  assert.equal(first.session.project.projectId,project.projectId)
  console.log('PASS created session opened from the plugin before subscribing or retrying')
  const settled=async count=>{
    const end=Date.now()+100000
    let runs
    do{
      await delay(300)
      runs=(await call('natsum/runs',{op:'snapshot',sessionId})).runs
    }while((runs.length<count||runs.some(row=>row.state==='running'))&&Date.now()<end)
    assert.equal(runs.length,count)
    assert(runs.every(row=>row.state==='completedSuccess'&&row.executor==='pi'&&row.answer.includes(marker)))
    const turns=(await call('natsum/history',{op:'load',sessionId})).turns
    assert.equal(turns.length,count)
    for(const turn of turns)assert.deepEqual(turn.source,{kind:'extension',pluginId:'e2e-ext-writes@inline'})
    const labels=page.locator('[data-v4-user-input-source-kind="extension"]')
    await labels.nth(count-1).waitFor({timeout:12000})
    assert.equal(await labels.count(),count)
    await page.getByText(marker).last().waitFor({timeout:12000})
  }
  await settled(1)
  const send={name:'sendToSession',input:{sessionId,prompt:'只复述我上一条消息要求记住的八位数字。不要使用工具。',requestId:'mac-write-2'}}
  const [receipt,retried]=await step([send,send])
  assert.equal(receipt.admission,'accepted')
  assert(receipt.operation.commandId)
  assert.equal(receipt.operation.commandId,retried.operation.commandId)
  await settled(2)
  if(out)await page.screenshot({path:path.join(out,'writes.png')})
  checks.push('extension creates, watches, opens and continues one native session, retries deliver once')
}
async function checkNativeMetrics(page,turn,id,file,checks,out=process.env.NATSUM_PRODUCT_REPORT){
  assert(turn.usage?.prompt_tokens>0 && turn.usage.completion_tokens>0,id+' reported input and output')
  const modelCalls=turn.modelCalls||[]
  assert(modelCalls.length>0 && new Set(modelCalls.map(c=>c.callId)).size===modelCalls.length,id+' observed distinct model calls')
  assert(modelCalls.every(c=>c.startedAt<=c.endedAt && c.state!=='running'),id+' settled clocks')
  for(const key of ['prompt_tokens','completion_tokens']){
    const total=modelCalls.reduce((n,call)=>n+(call.usage[key]||0),0)
    assert.equal(total,turn.usage[key],id+' model '+key+' counted once')
  }
  if(out)await fs.writeFile(path.join(out,id+'-stats.json'),JSON.stringify({calls:modelCalls.length,
    input:turn.usage.prompt_tokens,output:turn.usage.completion_tokens,context:turn.usage.last_prompt_tokens,
    steps:modelCalls.map(c=>({status:c.state,time:c.durationMs,tools:c.toolCallIds?.length??0,usage:c.usage}))},null,2))
  const usage=page.locator('[data-natsum-turn-usage="icon"]:visible').last()
  await usage.click({timeout:7500})
  assert.equal(await usage.innerText(),'')
  const usagePanel=page.locator('[data-natsum-stat-panel=usage]:visible').last()
  await usagePanel.waitFor({timeout:3500})
  const readings=usagePanel.locator('dd')
  assert((await readings.count())>=2,id+' native token buckets')
  const values=(await readings.allInnerTexts()).map(v=>Number(v.replace(/[^0-9]/g,'')))
  assert(values.includes(turn.usage.completion_tokens),id+' output tokens in native panel '+JSON.stringify(values)+' expected '+turn.usage.completion_tokens)
  await page.keyboard.press('Escape')
  await usagePanel.waitFor({state:'hidden',timeout:3500})
  const buttons=page.locator('[data-natsum-composer-stats] button:visible')
  assert.equal(await buttons.count(),4,id+' native composer stats')
  let breakdown=false
  for(const button of await buttons.all()){
    await button.click({timeout:3000})
    const panel=page.locator('[role=dialog]:visible').last()
    await panel.waitFor({timeout:4000})
    const text=await panel.innerText()
    assert(/\d/.test(text),id+' native composer reading')
    if(/上下文|context/i.test(await button.getAttribute('aria-label')||'')){
      assert.match(text,/系统提示词|System prompt/i)
      assert.match(text,/工具定义|Tool definitions/i)
      assert.match(text,/对话消息|Messages/i)
      assert.equal(await panel.locator('dd').count(),3)
      breakdown=true
      if(out)await page.screenshot({path:path.join(out,id+'-context.png')})
    }
    await page.keyboard.press('Escape')
    await panel.waitFor({state:'hidden',timeout:4000})
  }
  assert(breakdown,id+' context components')
  for(const view of ['trajectory','stats']){
    await page.getByTestId('natsum-view-tab-'+view).first().click({timeout:4500})
    const body=page.getByTestId('natsum-dumps-slot-'+view).locator('[data-natsum-dumps-body]').first()
    await body.getByText(/第 1 轮|Turn 1/).first().waitFor({timeout:6000})
    assert((await body.innerText()).includes(file),id+' '+view+' source turn')
    if(view==='stats'){
      const short=n=>n>=10000000?(n/1000000).toFixed(1)+'M':(n/1000).toFixed(n>=1000?1:2)+'K'
      const context=short(turn.usage.last_prompt_tokens),output=short(turn.usage.completion_tokens)
      const summary=body.locator('[data-turn="1"]').first()
      await summary.waitFor({timeout:4500})
      await summary.filter({hasText:output}).waitFor({timeout:4200}).catch(()=>{})
      const text=await summary.innerText()
      console.log('statistics',id,modelCalls.length,'calls',context,'context',output,'output')
      if(out)await page.screenshot({path:path.join(out,id+'-stats.png')})
      assert(!/未完成|Aborted|Incomplete/i.test(text),id+' completed turn in native stats: '+text.slice(0,320))
      assert(text.includes(output)&&text.includes(context),id+' expected '+context+' context, '+output+' output: '+text.slice(0,320))
    }
    if(out)await page.screenshot({path:path.join(out,id+'-'+view+'.png')})
  }
  await page.getByTestId('natsum-view-tab-conversation').first().click({timeout:4000})
  await usage.waitFor({timeout:6500})
  checks.push(id+' per-answer and composer metrics, context, timeline, session stats')
}

async function checkInstalledModes(page,kernel,menu,checks){
  const labels={'read-only':'仅可查看','workspace-write':'工作区内修改','danger-full-access':'完全权限'}
  const bindings={...kernel.capabilities.permissionModes,...kernel.capabilities.approvalPermissionModes}
  const toolbar=page.getByTestId('natsum-composer-tools').first()
  const button=toolbar.getByRole('button').first()
  const marker=page.getByTestId('v4-composer-plan-marker').first()
  const check=async key=>{
    const expected=key==='plan'?'read-only':key
    await page.waitForFunction(({id,key,expected,native})=>{
      const bar=document.querySelector('[data-testid=natsum-composer-tools]')
      return bar?.dataset.effectiveExecutor===id && bar.dataset.nativeMode===native
         && bar.dataset.effectivePermission===expected && bar.dataset.planActive===String(key==='plan')
    },{id:kernel.id,key,expected,native:bindings[key]},{timeout:7000})
    assert.match(await button.getAttribute('aria-label'),new RegExp(labels[expected]+'$'))
    assert.equal(await button.isDisabled(),key==='plan')
    assert.equal(await marker.isVisible(),key==='plan')
  }
  const click=async(op,item)=>{
    const [r]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/modes')&&r.request().postDataJSON().op===op),item.click()])
    assert(r.ok())
    const {value}=await r.json()
    assert(Number.isInteger(value.revision)&&value.revision>0)
    return value
  }
  await check('workspace-write')
  for(const key of ['read-only','danger-full-access','workspace-write']){
    await button.click()
    let item=page.getByText(labels[key],{exact:true}).last()
    if(out&&kernel.id==='claude'&&key==='workspace-write'){
      await item.waitFor()
      await item.hover()
      await page.screenshot({path:path.join(out,'permissions.png'),animations:'disabled',scale:'css'})
    }
    if(key==='danger-full-access'){
      await item.click()
      item=page.getByText('启用完全权限',{exact:true}).last()
      assert(await item.isDisabled())
      await page.getByText('我已了解风险，并愿意继续',{exact:true}).click()
    }
    const state=await click('permission',item)
    assert.equal(state.permissions.currentValue,key)
    assert.equal(state.permissions.effectiveValue,key)
    await check(key)
    if(key!=='workspace-write'||!bindings.plan)continue
    await menu.click()
    const plan=await click('plan',page.getByTestId('chat-composer-session-action-plan').first())
    assert.equal(plan.permissions.currentValue,key)
    assert.equal(plan.permissions.effectiveValue,'read-only')
    await check('plan')
    if(out&&kernel.id==='dsh'){
      await page.mouse.move(30,70)
      await page.screenshot({path:path.join(out,'plan.png'),animations:'disabled',scale:'css'})
    }
    const restored=await click('plan',marker.getByRole('button'))
    assert.equal(restored.permissions.effectiveValue,key)
    assert.equal(restored.revision,state.revision+2)
    await check(key)
  }
  checks.push(kernel.id+' permissions'+(bindings.plan?' + plan':''))
}

async function main(){
  assert.equal(process.platform,'darwin')
  const original = dataFor(os.homedir())
  const prior = await json(path.join(original,'desktop.json')).catch(()=>({}))
  const home = await fs.realpath(await fs.mkdtemp('/tmp/nat-product-'))
  const data = dataFor(home), workspace = path.join(home,'workspace')
  const port = await freePort(), url='http://127.0.0.1:'+port
  const config={port,workspace,deeksuckPort:await freePort()}
  for(const key of ['modelCatalog','modelPolicy','omlxSettings','omlxPort']) if(prior[key])config[key]=prior[key]
  const profile = path.join(home,'profile')
  const env = {HOME:home,CFFIXED_USER_HOME:home,XDG_CONFIG_HOME:path.join(home,'.config'),PATH:process.env.PATH,
    TMPDIR:home,LANG:'zh_CN.UTF-8',CODEX_HOME:path.join(home,'.codex'),CLAUDE_CONFIG_DIR:path.join(home,'.claude')}
  const errors=[],external=[],checks=[],failed=[]
  const inputResponses=new Set()
  let app,page,cancelProbe
  try{
    if(out)await fs.mkdir(out,{recursive:true})
    await fs.mkdir(data,{recursive:true})
    await fs.mkdir(workspace)
    await fs.writeFile(path.join(data,'desktop.json'),JSON.stringify(config),{mode:0o600})
    const extension=process.env.NATSUM_PRODUCT_EXTENSION==='1'
    const writes=process.env.NATSUM_PRODUCT_WRITES==='1'
    if(extension||writes){
      const dirs=[],enabledPlugins={}
      for(const suffix of [...extension?['mention']:[],...writes?['writes']:[]]){
        const sample='e2e-ext-'+suffix,plugin=path.join(data,sample)
        const fixture=path.join(__dirname,'../frontend/gloom-app/packages/desktop/test/e2e/fixtures/fs/plugins/plugin-extension-'+suffix,sample)
        await fs.cp(fixture,plugin,{recursive:true})
        await fs.rename(path.join(plugin,'.gloom-plugin'),path.join(plugin,'.zcode-plugin'))
        dirs.push(plugin)
        enabledPlugins[sample+'@inline']=true
      }
      const configFile=path.join(data,'kernel-homes/zcode/.zcode/cli/config.json')
      await fs.mkdir(path.dirname(configFile),{recursive:true,mode:0o700})
      await fs.writeFile(configFile,JSON.stringify({features:{mcp:true},
        plugins:{enabled:true,dirs,enabledPlugins}}),{mode:0o600})
      if(writes){
        // Same fixture grant as Gloom's sessions.write E2E, scoped to this throwaway profile.
        const folder=path.join(data,'features/.gloom/v2/extensions')
        await fs.mkdir(folder,{recursive:true,mode:0o700})
        await fs.writeFile(path.join(folder,'grants.json'), JSON.stringify({version:1,plugins:{
          'e2e-ext-writes@inline':{grants:['sessions.write'],consentedVersion:'1.0.0',consentedAt:Date.now(),consentRevision:2},
        }}),{mode:0o600})
      }
    }
    // Reuse the existing pinned Claude CLI modules only, never its settings or conversations.
    const cache=path.join(original,'kernels')
    for(const item of await fs.readdir(cache).catch(()=>[])){
      if(!/^claude-darwin-arm64-[a-f0-9]{16}$/.test(item))continue
      const modules=path.join(cache,item,'node_modules')
      if(!await fs.stat(modules).then(s=>s.isDirectory(),()=>false))continue
      await fs.mkdir(path.join(data,'kernels',item),{recursive:true})
      await fs.symlink(modules,path.join(data,'kernels',item,'node_modules'),'dir')
    }
    const launch=()=>_electron.launch({executablePath:path.join(appPath,'Contents/MacOS/Natsum'),
      args:['--user-data-dir='+profile,'--check-window'],env,timeout:120000})
    app=await launch()
    const identity=await app.evaluate(({app})=>({path:app.getPath('userData'),version:app.getVersion(),packaged:app.isPackaged}))
    assert(identity.packaged && identity.path.startsWith(home+'/'), 'Expected an isolated installed build')
    console.log('packaged',identity.version)
    const root=path.join(appPath,'Contents/Resources')
    const sha=async name=>(await fs.readFile(path.join(root,name+'.sha256'),'utf8')).trim().split(/\s+/)[0]
    const digest=createHash('sha256').update(await sha('core')+await sha('kernels')).digest('hex')
    const record=await json(path.join(data,'process.json'))
    assert.ok((await fs.stat(path.join(home,'.natsum/natsum.sqlite'))).isFile())
    assert.equal(await fs.stat(path.join(data,'natsum.sqlite')).catch(()=>null),null)
    if(extension||writes)assert.ok((await fs.stat(path.join(home,'.natsum/kernel-homes/zcode/.zcode/cli/config.json'))).isFile())
    checks.push('per-machine .natsum state')
    assert.equal(record.url,url);assert.equal(record.workspace,workspace);assert.equal(record.version,digest)
    const call=async (route,body={})=>{
      const r=await fetch(url+'/natsum-files/v1/'+route,{method:'POST',headers:{Origin:url,
        'Content-Type':'application/json','X-Natsum-Intent':'1'},body:JSON.stringify(body),signal:AbortSignal.timeout(25000)})
      assert.equal(r.status,200,route);return (await r.json()).value
    }
    const info=await call('workspace/info')
    assert.equal(info.root,workspace)
    // Only ever tear down a request submitted by this throwaway desktop. If
    // the UI assertion fails at a permission prompt, allow normal idle exit.
    function trackProbe({requestId,sessionId}){
      assert(requestId && sessionId)
      cancelProbe=async()=>{
        const state=async()=> (await call('natsum/runs',{op:'snapshot',sessionId})).runs
          .find(row=>row.requestId===requestId || row.id===requestId)?.state
        if(await state()!=='running')return
        await call('natsum/chat/cancel',{requestId})
        for(let i=0;i<100&&await state()==='running';i++)await delay(100)
      }
    }
    console.log('kernels',info.executors.map(k=>[k.id,k.ready]))
    assert.deepEqual(info.executors.map(k=>k.id).sort(),Object.keys(names).sort())
    assert(info.executors.every(k=>k.ready||k.installable))
    const owners=await call('natsum/gloom',{service:'runtime',method:'describe',args:[]})
    if(out)await fs.writeFile(path.join(out,'description.json'),JSON.stringify(owners,null,2))
    const attach=async()=>{
    page=await app.firstWindow({timeout:70000})
    page.on('pageerror',e=>{if(!errors.includes(e.message))console.error('renderer error',e.stack?.slice(0,2000));errors.push(e.message)})
    page.on('response',async r=>{
      if(r.status()<400)return
      const route=new URL(r.url()).pathname, body=r.request().postDataJSON()||{}
      const failure=await r.json().catch(()=>null)
      const info=[r.status(),route,body.op,body.service,body.method,body.args?.[0]?.event,failure?.error?.code]
      // The isolated account port deliberately has no listening server.
      if(route.endsWith('/auth/session')&&r.status()===503&&failure?.error?.code==='account_unavailable')return
      failed.push(info);console.log('HTTP',...info,failure?.error?.message?.slice(0,130))
    })
    page.on('request',r=>{const u=new URL(r.url());if(/^https?:$/.test(u.protocol)&&u.origin!==url)external.push(u.hostname)})
    await page.waitForURL(url+'/assets/electron/natsum.html**',{timeout:40000})
    }
    await attach()
    const executor=page.getByTestId('natsum-executor').first(), menu=page.getByTestId('chat-attachment-button').first()
    await executor.waitFor({timeout:30000})
    await page.locator('[contenteditable=true]:visible').last().waitFor()
    for(let i=0;i<40&&!await fs.stat(path.join(data,'window-check')).catch(()=>false);i++)await delay(250)
    assert.equal(await fs.readFile(path.join(data,'window-check'),'utf8'),'ready')
    if(out)await page.screenshot({path:path.join(out,'native.png')})
    if(process.env.NATSUM_PRODUCT_KNOWLEDGE==='1'){
      const prefs=async enabled=>{
        await page.getByTestId('task-settings-button').first().click({timeout:10000})
        await page.getByTestId('settings-section-nav-browser').first().click({timeout:7000})
        const control=page.getByRole('switch',{name:'启用浏览器控制'}).first()
        await control.waitFor({timeout:6000})
        await page.waitForFunction(()=>document.querySelector('[role="switch"][aria-label="启用浏览器控制"]')?.getAttribute('disabled')==null)
        assert.equal(await control.getAttribute('aria-checked'),String(!enabled))
        await control.click()
        for(let n=0;n<90;n++){
          if((await call('natsum/knowledge',{op:'browser'})).enabled===enabled)break
          await delay(150)
        }
        assert.equal((await call('natsum/knowledge',{op:'browser'})).enabled,enabled)
        await page.waitForFunction(next=>{
          const el=document.querySelector('[role="switch"][aria-label="启用浏览器控制"]')
          return el?.getAttribute('aria-checked')===String(next)&&!el.disabled
        },enabled,{timeout:8000})
        assert(!/安装扩展|安装插件|chrome:\/\/extensions/.test(await page.locator('body').innerText()))
        if(out)await page.screenshot({path:path.join(out,'browser-'+enabled+'.png'),animations:'disabled'})
        await page.getByTestId('settings-section-nav-computerUse').first().click({timeout:6000})
        const computer=page.getByTestId('computer-control-toggle')
        await computer.waitFor({timeout:6000})
        await page.waitForFunction(()=>document.querySelector('[data-testid="computer-control-toggle"]')?.getAttribute('disabled')==null)
        assert.equal(await computer.getAttribute('aria-checked'),String(!enabled))
        await computer.click()
        await page.waitForFunction(next=>document.querySelector('[data-testid="computer-control-toggle"]')?.getAttribute('aria-checked')===String(next),enabled,{timeout:8000})
        if(enabled){
          await page.getByText('辅助功能',{exact:true}).first().waitFor({timeout:4000})
          await page.getByText('屏幕录制',{exact:true}).first().waitFor({timeout:4000})
        }
        if(out)await page.screenshot({path:path.join(out,'computer-'+enabled+'.png'),animations:'disabled'})
        await page.getByText('返回工作区',{exact:true}).first().click()
      }
      await prefs(true)
      // HTTP settings can work while the original plugin/sync port on a
      // reloaded renderer is still waiting for a startup state snapshot.
      await page.addInitScript(()=>{
        const state=window.__nativeHandshake={ready:null,port:null}
        window.addEventListener('message',e=>{
          if(e.source!==window)return
          if(e.data?.type==='gloom:database-startup-state'&&e.data.state?.phase==='ready')state.ready=e.data.state.startupId
          if(e.data?.type==='gloom:service-port'&&e.ports.length)state.port=e.data.databaseStartupId
        })
      })
      await page.reload({waitUntil:'domcontentloaded'})
      await executor.waitFor({timeout:30000})
      await page.waitForFunction(()=>window.__nativeHandshake?.port&&window.__nativeHandshake.port===window.__nativeHandshake.ready,null,{timeout:10000})
      checks.push('matching Window Host startup proof and assigned port after reload')
      await prefs(false)
      checks.push('native browser / desktop control consent, macOS permissions, reload and revocation')
      await require('./api-settings-browser.cjs')({page,output:out,report:{checks}})
      await page.getByText('返回工作区',{exact:true}).first().click()
    }
    for(const [id,label] of Object.entries(names)){
      await executor.click({timeout:5000})
      const option=page.getByRole('option',{name:label}).first()
      assert(await option.isEnabled(),id)
      await option.click({timeout:5000})
      assert.match(await executor.innerText(),label)
      await menu.click({timeout:5000})
      const plan=page.getByTestId('chat-composer-session-action-plan')
      if(id!=='pi')await plan.waitFor({timeout:5000})
      else assert.equal(await plan.count(),0)
      if(out&&id==='dsh')await page.screenshot({path:path.join(out,'actions.png'),animations:'disabled',scale:'css'})
      await page.keyboard.press('Escape')
      await plan.waitFor({state:'hidden',timeout:3000})
      if(process.env.NATSUM_PRODUCT_MODES==='1'){
        await checkInstalledModes(page,info.executors.find(k=>k.id===id),menu,checks)
      }
      checks.push(id)
    }
    console.log('menus',checks)
    if(extension){
      const listing=await call('natsum/gloom',{service:'pluginManagement',method:'listPlugins',executor:'zcode',args:[{workspacePath:workspace}]})
      assert(listing.plugins.some(row=>row.id==='e2e-ext-mention@inline'&&row.enabled),'isolated extension was not discovered')
      const editor=page.locator('[contenteditable=true]:visible').last()
      await editor.click()
      await page.keyboard.insertText('@qxjv')
      const item=page.getByText('E2E qxjv #2',{exact:true}).first()
      await item.waitFor({timeout:16000})
      if(out)await page.screenshot({path:path.join(out,'extension.png')})
      await item.click()
      // The editor renders a chip with a localized label. Its serialized text belongs on the wire.
      await editor.getByText('E2E qxjv #2',{exact:true}).first().waitFor({timeout:6000})
      await page.keyboard.press('ArrowRight')
      checks.push('original extension mention')
    }
    if(process.env.NATSUM_PRODUCT_LIVE==='1'){
      const loaded=(await call('natsum/models')).models.filter(m=>m.provider==='oMLX'&&m.loaded)
      assert.equal(loaded.length,1,'Run this opt-in suite with exactly one resident local model')
      assert(info.executors.every(k=>k.ready),'All seven engines must already be installed')
      const order=Object.keys(names).reverse()
      for(const id of order){
        const marker=String(randomInt(100000,999999)),file=id+'-proof.txt'
        await fs.writeFile(path.join(workspace,file),marker)
        if(id!==order[0]){
          await page.getByTestId('task-new-button').first().click({timeout:5000})
          await executor.click()
          await page.getByRole('option',{name:names[id]}).first().click()
          await page.locator('[contenteditable=true]:visible').last().click()
        }else if(!extension)await page.locator('[contenteditable=true]:visible').last().click()
        assert.match(await executor.innerText(),names[id])
        const next=page.waitForRequest(r=>r.url().endsWith('/chat')&&r.method()==='POST',{timeout:15000})
        await page.keyboard.insertText('使用文件读取工具查看 '+file+'。最终只回答文件里的六位数。')
        await page.keyboard.press('Enter')
        const input=(await next).postDataJSON()
        trackProbe(input)
        assert.equal(input.executor,id)
        assert.equal(input.provider,'oMLX')
        assert.equal(input.model,loaded[0].id)
        if(extension&&id===order[0])assert(JSON.stringify(input).includes('E2E_MENTION_INSERT[qxjv#2]'))
        const end=Date.now()+140000
        let turn
        do{
          await delay(400)
          const history=await call('natsum/runs',{op:'snapshot',sessionId:input.sessionId})
          turn=history.runs.find(row=>row.id===input.requestId || row.requestId===input.requestId)
          for(const q of history.pendingQuestions??[]){
            if(inputResponses.has(q.id))continue
            const {name,preview}=q.native||{},args=preview?.rawInput??preview?.input??{}
            const filePath=args.path??args.filePath??args.file_path??preview?.locations?.[0]?.path
            const reading=name?.toLowerCase()==='read'&&filePath&&path.resolve(workspace,filePath)===path.join(workspace,file)
            const glob=name?.toLowerCase()==='glob'&&[file,'**/'+file].includes(args.pattern)&&(!args.path||path.resolve(workspace,args.path)===workspace)
            const ask=q.questions[0],choices=ask.options??[],chosen=choices.findIndex(o=>['once','allow_once','allowOnce'].includes(o.id))
            assert((reading||glob)&&chosen>=0,'unexpected permission '+name)
            const acp=ask.intent?.kind==='acp-permission'
            const card=acp?page.getByRole('listbox',{name:'需要权限'}):page.locator('[data-elicitation-dialog-card]:visible').first()
            const option=acp?card.getByRole('option').filter({hasText:'仅允许这一次'}):card.getByRole('option').nth(chosen)
            await option.waitFor({timeout:8000})
            if(acp){
              assert.equal(choices[chosen].kind,'allow_once')
              assert.equal(await card.getByRole('option').count(),choices.length)
              const visible=await card.locator('../..').innerText()
              assert(visible.includes(reading?file:args.pattern),'permission must identify the requested file')
              if(reading)assert(!visible.includes('暂无结果'),'file access has no result before permission')
              if(out)await page.screenshot({path:path.join(out,id+'-permission.png')})
            }else assert((await option.innerText()).includes(choices[chosen].label))
            const receipt=page.waitForResponse(r=>r.url().endsWith('/question')&&r.request().postDataJSON().id===q.id)
            await option.click()
            const sent=await receipt
            assert(sent.ok())
            assert.equal(sent.request().postDataJSON().answers[ask.id],choices[chosen].id)
            inputResponses.add(q.id)
          }
        }while(Date.now()<end&&(!turn||turn.state==='running'))
        assert.equal(turn?.state,'completedSuccess',id+' '+(turn?.error??''))
        assert.equal(turn.executor,id)
        const caps=info.executors.find(k=>k.id===id).capabilities
        const binding=caps.permissionModes['workspace-write']
        assert.equal(turn.permission,'workspace-write',id)
        assert.equal(turn.nativeMode,binding,id)
        assert.equal(turn.planActive,false,id)
        assert.equal(turn.modeRevision,input.modeRevision,id)
        assert.equal(await fs.readFile(path.join(workspace,file),'utf8'),marker)
        assert(turn.answer.includes(marker)&&turn.tools?.some(tool=>tool.state==='succeeded'),id+' result provenance')
        // Some CLIs include an introductory sentence in the same block as the final number.
        await page.getByText(marker).last().waitFor({timeout:12000})
        if(out)await page.screenshot({path:path.join(out,id+'-reply.png')})
        if(process.env.NATSUM_PRODUCT_METRICS==='1')await checkNativeMetrics(page,turn,id,file,checks)
        console.log('inference',id,'read independent file')
      }
    }
    if(process.env.NATSUM_PRODUCT_BACKGROUND==='1'){
      const marker=String(randomInt(1000000,9999999))
      for(let i=1;i<=6;i++)await fs.writeFile(path.join(workspace,'hop-'+i+'.txt'),i<6?'hop-'+(i+1)+'.txt':marker)
      await page.getByTestId('task-new-button').first().click()
      await executor.click()
      await page.getByRole('option',{name:names.pi}).first().click()
      const editor=page.locator('[contenteditable=true]:visible').last()
      const next=page.waitForResponse(r=>r.url().endsWith('/chat')&&r.request().method()==='POST')
      await editor.click()
      await page.keyboard.insertText('从 hop-1.txt 开始，每轮只用 read 读取一个文件，按文件给出的下一个文件名逐个读到最后。只回答最后的七位数。')
      await page.keyboard.press('Enter')
      const response=await next,input=response.request().postDataJSON()
      trackProbe(input)
      assert.equal(response.headers()['x-natsum-run-owner'],'server')
      const snapshot=async()=> (await call('natsum/runs',{op:'snapshot',sessionId:input.sessionId})).runs.find(row=>row.requestId===input.requestId)
      assert.equal((await snapshot())?.state,'running')
      const initial=await json(path.join(data,'process.json'))
      assert.equal(initial.desktopPid,app.process().pid)
      await app.close()
      app=undefined
      assert(await alive(initial.pid),'closing a busy window stopped its backend')
      console.log('at desktop exit', (await snapshot()).state)
      app=await launch()
      await attach()
      const reclaimed=await json(path.join(data,'process.json'))
      assert.equal(reclaimed.pid,initial.pid)
      assert.equal(reclaimed.desktopPid,app.process().pid)
      const end=Date.now()+150000
      let last=await snapshot()
      while(last.state==='running'&&Date.now()<end){await delay(500);last=await snapshot()}
      assert.equal(last.state,'completedSuccess')
      assert(last.answer.includes(marker))
      assert(last.tools?.filter(tool=>tool.state==='succeeded').length>=6)
      if(!await page.getByText(marker).last().isVisible()){
        const listing=await call('natsum/history',{op:'list',limit:20,offset:0})
        const item=listing.sessions.find(row=>row.id===input.sessionId)
        assert(item?.title)
        await page.getByText(item.title,{exact:true}).first().click({timeout:16000})
      }
      await page.getByText(marker).last().waitFor({timeout:11000})
      if(out)await page.screenshot({path:path.join(out,'background.png')})
      checks.push('quit during task, resume original owner, inspect result after reopening')
    }
    if(writes)await checkSessionWrites(page,call,data,checks,path.join(home,'.natsum'))
    if(app){await app.close();app=null}
    assert.deepEqual(errors,[]);assert.deepEqual(external,[]);assert.deepEqual(failed,[])
    console.log(JSON.stringify({version:identity.version,digest,checks,errors,external}))
  }catch(error){
    if(out&&page&&page.url().startsWith(url+'/'))await page.screenshot({path:path.join(out,'failed.png'),timeout:3000}).catch(()=>{})
    console.error('Completed',checks,'errors',errors.slice(-3),'external',external)
    console.error(error.message)
    if(cancelProbe)await cancelProbe().catch(()=>{})
    throw error
  }finally{
    if(app)await app.close().catch(()=>{})
    const record=await json(path.join(data,'process.json')).catch(()=>null)
    if(record?.url===url&&record.workspace===workspace){
      for(let i=0;i<450&&await alive(record.pid);i++)await delay(100)
      if(await alive(record.pid))throw Error('Isolated service is still busy, preserving '+home)
    }
    await fs.rm(home,{recursive:true,force:true,maxRetries:3})
  }
}
if(require.main===module)main().catch(e=>{console.error(e);process.exitCode=1})
module.exports={checkNativeMetrics}
