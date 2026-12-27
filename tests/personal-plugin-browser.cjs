// Gloom's existing store, pointed only at a temporary verified personal source.
const assert=require('node:assert/strict'),path=require('node:path')
module.exports=async function({page,source,output,report}){
 const t=name=>page.getByTestId(name)
 const click=name=>t(name).first().click({timeout:9000})
 const shot=name=>page.screenshot({path:path.join(output,name+'.png')})
 const id='frontend-design@natsum-acceptance'
 const action=name=>page.locator('[data-testid="plugin-store-'+name+'"][data-plugin-id="'+id+'"]:visible').first()
 const receipt=method=>page.waitForResponse(res=>{
  if(!res.url().endsWith('/gloom'))return false
  const body=res.request().postDataJSON()
  return body?.method===method&&!body?.args?.[0]?.dryRun
 },{timeout:20000})
 async function perform(method,cb){
  const [response]=await Promise.all([receipt(method),cb()])
  assert(response.ok(),method+' failed ('+response.status()+')')
  return (await response.json()).value
 }
 await click('plugin-store-sidebar-open')
 await click('plugin-settings-add')
 await click('plugin-store-add-source-menu-item')
 await t('plugin-store-add-source-input').fill(source)
 await click('plugin-store-add-source-risk-acknowledgement')
 await perform('addPluginMarketplace',()=>click('plugin-store-add-source-submit'))
 await t('plugin-store-add-source-dialog').waitFor({state:'hidden'})
 await click('plugin-store-segment-personal')
 await action('install').waitFor()
 await shot('marketplace')
 await perform('installPlugin',()=>action('install').click())
 await action('item-menu').waitFor()
 await shot('installed')
 report.checks.push('Gloom marketplace delivery and real installation')
 async function toggle(){
  const control=action('card').getByRole('switch')
  const next=(await control.getAttribute('aria-checked'))!=='true'
  await perform('setPluginEnabled',()=>control.click())
  await action('card').locator('[role="switch"][aria-checked="'+next+'"]').waitFor()
  return next
 }
 const original=!(await toggle())
 assert.equal(await toggle(),original)
 if(!original)assert.equal(await toggle(),true)
 report.checks.push('native switch writes persisted plugin state')
 await page.reload()
 await click('plugin-store-sidebar-open')
 const installed=page.locator('[data-testid="plugin-settings-plugin-row"][data-plugin-id="'+id+'"]')
 await installed.waitFor()
 await shot('plugin-after-reload')
 if(process.env.NATSUM_PLUGIN_PICK){
  await page.goto(new URL(page.url()).origin,{waitUntil:'domcontentloaded'})
  const kernel=process.env.NATSUM_MODE_UI
  if(!process.env.NATSUM_AUTOROUTE_UI){
   const names={pi:/^Pi\b/i,dsh:/DSH|DeepSeek/i,zcode:/ZCode/i,codex:/Codex/i,claude:/Claude/i,opencode:/OpenCode/i,loop:/^Loop\b/i}
   await t('natsum-executor').first().click()
   await page.getByRole('option',{name:names[kernel??'zcode']}).first().click()
  }
  if(kernel==='zcode'&&!process.env.NATSUM_AUTOROUTE_UI){
   const perm=t('natsum-composer-tools').getByRole('button').first()
   await perm.click()
   await page.getByText('工作区内修改',{exact:true}).click()
   await perm.getByText('工作区内修改',{exact:true}).waitFor()
  }
  const input=page.locator('[contenteditable=true]:visible').last()
  await input.click()
  await page.keyboard.insertText('$frontend-design')
  const entry=page.locator('[role=option]:visible').filter({hasText:'frontend-design'}).first()
  await entry.waitFor({timeout:8000})
  await shot('skill-pick')
  await entry.click()
  assert.match(await input.innerText(),/frontend-design/)
  if(kernel){
   const task=page.waitForResponse(r=>r.url().endsWith('/chat'),{timeout:25000})
   await page.keyboard.insertText(' 仅根据刚引用的技能正文，逐字回复第一个二级英文标题。可用原生 Skill 加载，禁止其他工具，不联网，不写文件。')
   await page.keyboard.press('Enter')
   const response=await task,query=response.request().postDataJSON()
   assert.equal(response.status(),200)
   assert.equal(response.headers()['x-natsum-executor'],kernel)
   const raw=query.messages.at(-1).content
   assert(raw.includes('frontend-design'))
   console.log('skill mention',kernel,raw.startsWith('[$')?'markdown':'text',raw.length)
   await t('v4-stop').filter({visible:true}).last().waitFor({state:'hidden',timeout:75000})
   const row=await page.evaluate(async sessionId=>(await (await fetch('/natsum-files/v1/natsum/runs',{
    method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Intent':'1'},
    body:JSON.stringify({op:'snapshot',sessionId})
   })).json()).value.runs.at(-1),query.sessionId)
   console.log('skill runtime',row.state,row.tools?.map(t=>[t.name,t.state]),Boolean(row.answer?.toLowerCase().includes('ground your designs in the subject matter')))
   assert.equal(row.state,'completedSuccess')
   assert.match(row.answer,/ground your designs in the subject matter/i)
   await shot('skill-result')
   report.checks.push('skill text verified from real model output, '+kernel)
  }else{
   await page.keyboard.press('Meta+a')
   await page.keyboard.press('Backspace')
  }
  report.checks.push('original skill lookup and insertion after reload')
  await click('plugin-store-sidebar-open')
 }
 await page.getByText('浏览插件市场',{exact:true}).first().click()
 await click('plugin-store-segment-personal')
 await action('item-menu').click()
 await action('menu-uninstall').click()
 await perform('uninstallPlugin',()=>click('plugin-store-uninstall-confirm'))
 await action('install').waitFor()
 await click('plugin-store-sources-open')
 const row=t('plugin-store-source-row').filter({hasText:'natsum-acceptance'})
 await perform('removePluginMarketplace',()=>row.getByTestId('plugin-store-source-remove').click())
 await row.waitFor({state:'hidden'})
 report.checks.push('native reload, uninstall and source removal')
}
