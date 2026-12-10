// End-to-end QA uses one resident Qwen4 turn, an isolated workspace and only the bundled demo MCP.
const {chromium} = require('../frontend/gloom-app/node_modules/playwright-core')
const {mkdirSync,writeFileSync,readFileSync,existsSync} = require('node:fs')
const {join} = require('node:path')
const assert = require('node:assert/strict')
const origin = process.env.NATSUM_TEST_ORIGIN || 'http://127.0.0.1:5198'
const out = join(__dirname,'../reports/agent-browser')
const demo = 'mcp__natsum-demo__add'
const model = 'Qwen4-35B-A3B-SC117-UD-Q8_K_XL'
const facts = {checks:{},errors:[],external:[],approvals:[]}
const replay = process.argv.includes('--replay')
mkdirSync(out,{recursive:true})
const save = () => writeFileSync(join(out,replay?'replay.json':'run.json'),JSON.stringify(facts,null,2)+'\n')
const prompt='请实际使用工具完成以下任务，不要用文本模拟。首先调用一次 delegate_tasks，在同一次调用中并行派两名子代理，各自必须用 read_file 分别读取 sample.txt 和 second.txt，各只向你返回文件中的数字。你收到两个结果后，必须使用 mcp__natsum-demo__add 将这两个数字相加，然后用 write_file 把计算结果写入 sum.txt，文件里仅写数字。确认写入成功后最终只回复结果数字。'
async function api(path,body={}){
  const r=await fetch(origin+'/natsum-files/v1/'+path,{method:'POST',headers:{Origin:origin,'Content-Type':'application/json'},body:JSON.stringify(body)})
  assert.equal(r.status,200)
  return (await r.json()).value
}
async function run(){
  assert.match(origin,/^http:\/\/127\.0\.0\.1:[0-9]+$/)
  const {root}=await api('workspace/info')
  assert.match(root,/\/natsum-e2e\.[a-zA-Z0-9]+$/)
  assert.match(readFileSync(join(root,'sample.txt'),'utf8'),/37/)
  assert.match(readFileSync(join(root,'second.txt'),'utf8'),/5/)
  if(!replay) assert.ok(!existsSync(join(root,'sum.txt')), 'Use --replay to inspect a finished test without calling the model again')
  if(replay) {
    const prior=(await api('natsum/history',{op:'list'})).sessions
    if (!prior.some(h=>h.id==='qa-alt')) await api('natsum/history',{op:'append',sessionId:'qa-alt',expectedTurnCount:0,
      turn:{id:'qa-alt-turn',text:'跨界面测试会话',answer:'共享历史验证值 83',reasoning:'',model,provider:'oMLX',
        started:Date.now()-400,ended:Date.now(),state:'completedSuccess',requestedExecutor:'pi'}})
  }
  const selected=(await api('natsum/models')).models.find(m=>m.id===model)
  if(!replay) assert.equal(selected?.loaded,true)
  facts.model=selected.id
  facts.engine=selected.engine
  const browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless:true,args:['--disable-background-networking','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']})
  const p=await browser.newPage({viewport:{width:1500,height:970},locale:'zh-CN',serviceWorkers:'block'})
  p.setDefaultTimeout(9000)
  const t=id=>p.getByTestId(id)
  const shot=async name=>{await p.waitForTimeout(220);await p.screenshot({path:join(out,name+'.png')})}
  const esc=async()=>{await p.keyboard.press('Escape');await p.waitForTimeout(230)}
  p.on('pageerror',e=>facts.errors.push(e.message.slice(0,220)))
  p.on('response',r=>{if(r.status()>=400)facts.errors.push([r.status(),new URL(r.url()).pathname])})
  await p.route('**/*',r=>{
    const target=new URL(r.request().url()).origin
    if(target!==origin){facts.external.push(target);return r.abort()}
    return r.continue()
  })
  try {
    await p.goto(origin,{waitUntil:'domcontentloaded'})
    await t('natsum-effort').waitFor()
    await t('natsum-composer-tools').waitFor()
    if(!replay) {
      await t('plugin-store-sidebar-open').click()
      await p.locator('[data-settings-section-nav=mcp]').click()
      const toggle=t('mcp-server-row-natsum-demo').getByRole('switch')
      await toggle.waitFor()
      if(await toggle.getAttribute('aria-checked')!=='true') await toggle.click()
      const tool=p.locator('[data-mcp-tool="'+demo+'"]')
      await tool.waitFor()
      await tool.locator('summary').click()
      await shot('mcp')
      facts.checks.mcp=true
      await t('settings-back-button').click()
      await t('natsum-composer-tools').locator('button').first().click()
      await p.getByText('工作区内修改',{exact:true}).filter({visible:true}).last().click()
      await t('natsum-composer-tools').getByText('工作区内修改',{exact:true}).waitFor()
      await shot('ready')
      const editor=p.locator('[contenteditable=true]:visible').first()
      await editor.click()
      await p.keyboard.insertText(prompt)
      const response=p.waitForResponse(r=>r.url().endsWith('/natsum/chat'),{timeout:15000})
      await editor.press('Enter')
      const r=await response
      assert.equal(r.status(),200)
      facts.executor=r.headers()['x-natsum-executor']
      const payload=r.request().postDataJSON()
      assert.equal(payload.model,model)
      facts.effort=payload.effort
      const start=Date.now()
      let ended=false
      const finish=r.body().then(body=>{ended=true;return body})
      while(!ended && Date.now()-start<240000){
        const approval=t('natsum-approval')
        if(await approval.isVisible()){
          const label=await approval.innerText()
          const name=label.includes(demo)?'mcp':label.includes('sum.txt')?'write':undefined
          if(!name || facts.approvals.includes(name)) {
            await t('natsum-deny').click()
            throw new Error('Unexpected QA approval')
          }
          if(name==='mcp') assert.ok(label.includes('37')&&label.includes('5'))
          if(name==='write') assert.ok(label.includes('+42'))
          await shot('approval-'+name)
          await t('natsum-allow').click()
          facts.approvals.push(name)
          await approval.waitFor({state:'hidden'})
        }
        await p.waitForTimeout(160)
      }
      assert.ok(ended,'integrated turn timeout')
      facts.wallSeconds=(Date.now()-start)/1000
      const events=(await finish).toString().trim().split('\n').map(line=>JSON.parse(line))
      facts.usage=events.filter(e=>e.kind==='usage').at(-1)?.usage
      facts.tools=events.filter(e=>e.kind==='tool' && e.state!=='running')
        .map(({id,name,state,step,started,ended,parent,depth,executor})=>({id,name,state,step,started,ended,parent,depth,executor}))
      facts.last=events.at(-1)?.kind
      if(facts.last==='error')facts.errors.push(events.at(-1).message)
      facts.answerMatches=events.filter(e=>e.kind==='text').map(e=>e.text).join('').trim().endsWith('42')
      console.log('REAL',JSON.stringify({usage:facts.usage,tools:facts.tools.map(e=>e.name+' '+e.state),last:facts.last,errors:facts.errors}))
      save()
      const children=facts.tools.filter(e=>e.name==='subagent'&&e.state==='succeeded')
      assert.equal(children.length,2)
      assert.ok(Math.max(...children.map(e=>e.started))<Math.min(...children.map(e=>e.ended)))
      assert.ok(children.every(c=>facts.tools.some(e=>e.name==='read_file'&&e.state==='succeeded'&&e.parent===c.id)))
      assert.ok(facts.tools.some(e=>e.name===demo&&e.state==='succeeded'))
      assert.ok(facts.tools.some(e=>e.name==='write_file'&&e.state==='succeeded'))
      assert.equal(facts.last,'done')
      assert.equal(facts.answerMatches,true)
      assert.deepEqual(facts.approvals,['mcp','write'])
      facts.checks.parallel=true
      facts.checks.file=readFileSync(join(root,'sum.txt'),'utf8').trim()==='42'
      assert.ok(facts.checks.file)
    } else {
      await t('sidebar').getByText(/请实际使用工具完成以下任务/).first().click()
    }
    await t('natsum-tool-activity').waitFor()
    await p.waitForTimeout(500)
    const stats=p.locator('[data-natsum-composer-stats]').last()
    facts.stats=await stats.innerText()
    assert.equal(await t('sidebar').locator('[aria-label=工作区工具]').count(),0)
    await t('natsum-tools-open').waitFor()
    await shot('result')
    await require('../frontend/dumps-bridge/tests/composer-performance.cjs')(p,{expectSpeed:true})
    facts.checks.stats=true
    const assertEmbedded=async()=>{
      assert.equal(await p.getByRole('dialog').filter({visible:true}).count(),0)
      assert.equal(await t('natsum-native-dumps-open').count(),0)
      assert.equal(await p.locator('iframe[src*="/assets/dumps/"]').count(),0)
      assert.equal(p.frames().filter(f=>f.url().includes('/assets/dumps/')).length,0)
      assert.equal(await t('sidebar').filter({visible:true}).count(),1)
      assert.equal(await p.locator('[contenteditable=true]:visible').count(),1)
    }
    const editor=p.locator('[contenteditable=true]:visible').first()
    const draft='保留 Gloom 未发送草稿'
    await editor.click();await p.keyboard.insertText(draft)
    await t('natsum-tool-activity').click()
    const timeline=t('natsum-dumps-slot-timeline')
    await timeline.locator('[data-timeline-dock-open=true]').waitFor()
    await timeline.locator('[data-tab=tasks]').click()
    await timeline.getByText('write_file',{exact:true}).first().waitFor()
    await assertEmbedded()
    await shot('collaboration')
    facts.checks.trace=true
    await t('natsum-dock-open-team').click()
    await t('natsum-dumps-slot-team').waitFor()
    await p.waitForFunction(()=>{const all=[document];for(const root of all){for(const node of root.querySelectorAll('*')){if(node.shadowRoot)all.push(node.shadowRoot)}if(root.querySelectorAll('[data-team-task]').length===2)return true}return false},null,{timeout:20000})
    await shot('team')
    facts.checks.nativeTeamBoard=true
    await t('natsum-dock-open-files').click()
    await p.getByText('sum.txt',{exact:true}).filter({visible:true}).first().click()
    await p.getByText('加入下一轮',{exact:true}).filter({visible:true}).first().waitFor()
    await assertEmbedded()
    assert.equal(await editor.innerText(),draft)
    facts.checks.soleComposerAndDraft=true
    await t('natsum-dock-open-workflow').click()
    await t('natsum-workflow-panel').waitFor()
    await assertEmbedded()
    facts.checks.inlineWorkflow=true
    await t('natsum-dock-open-terminal').click()
    await t('natsum-workspace-terminal').waitFor()
    await assertEmbedded()
    facts.checks.inlineTerminal=true
    await t('plugin-store-sidebar-open').click()
    const manager=t('natsum-plugin-manager')
    await manager.waitFor()
    assert.equal(await p.getByRole('dialog').count(),0)
    const audit=t('natsum-dumps-plugin-audit')
    await audit.waitFor({timeout:22000})
    await p.getByText(/113\s*\/\s*113/).filter({visible:true}).first().waitFor({timeout:22000})
    facts.checks.native=113
    await shot('plugins')
    const toggle=manager.locator('[data-plugin-row="ui-plan"]').getByRole('switch')
    assert.equal(await toggle.getAttribute('aria-checked'),'true')
    await toggle.click()
    await p.waitForFunction(()=>document.querySelector('[data-plugin-row="ui-plan"] [role=switch]')?.getAttribute('aria-checked')==='false')
    const prefs=(await api('natsum/settings')).values
    assert.ok(prefs.natsumDumpsDisabledPlugins.includes('@dumps/dumps-client-ui-plan'))
    await toggle.click()
    await p.waitForFunction(()=>document.querySelector('[data-plugin-row="ui-plan"] [role=switch]')?.getAttribute('aria-checked')==='true')
    assert.ok(!(await api('natsum/settings')).values.natsumDumpsDisabledPlugins.includes('@dumps/dumps-client-ui-plan'))
    facts.checks.sharedPluginSettings=true
    await t('settings-back-button').click()
    await t('natsum-composer-tools').locator('button').first().click()
    await p.getByText('工作区内修改',{exact:true}).filter({visible:true}).last().click()
    await t('natsum-composer-tools').getByText('工作区内修改',{exact:true}).waitFor()
    facts.checks.nativePermission=true
    assert.equal(await p.getByText('预览版说明',{exact:true}).filter({visible:true}).count(),0)
    if(replay){
      await t('sidebar').getByText('跨界面测试会话',{exact:true}).first().click()
      await p.getByText(/共享历史验证值 83/).filter({visible:true}).first().waitFor()
      await t('sidebar').getByText(/请实际使用工具完成以下任务/).first().click()
      await t('natsum-tool-activity').waitFor()
      facts.checks.sharedHistory=true
    }
    console.log('UI',JSON.stringify({checks:facts.checks,stats:facts.stats,errors:facts.errors,external:facts.external}))
    assert.equal(facts.external.length,0)
    assert.equal(facts.errors.length,0)
  } catch(err) {
    await shot('diagnostic').catch(()=>{})
    console.log('STOP',JSON.stringify({checks:facts.checks,approvals:facts.approvals,errors:facts.errors,stats:facts.stats}))
    throw err
  } finally { save(); await browser.close() }
}
run().catch(e=>{console.error(e.message.slice(0,700),e.stack.split('\n').filter(line=>line.includes('agent-workbench')).slice(-2));process.exitCode=1})

