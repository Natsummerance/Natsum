// NATSUM_KNOWLEDGE_UI=1 NATSUM_PROJECT_DIST=... node tests/projects-browser.cjs
const assert = require('node:assert/strict')
const path = require('node:path')
module.exports = async ({ page, info, output, report }) => {
  const dialog = page.getByTestId('knowledge-dialog')
  const byId = name => dialog.getByTestId('knowledge-' + name)
  const open = async () => {
    await page.locator('[data-composer-action-menu] button:visible').first().click()
    await page.getByTestId('chat-composer-session-action-knowledge').first().click()
    await dialog.waitFor()
  }
  if(process.env.NATSUM_KNOWLEDGE_UI==='provider')return require('./api-settings-browser.cjs')({page,info,output,report})
  if(process.env.NATSUM_KNOWLEDGE_UI==='toolrefs'){
    await page.goto(info.origin+'/?session=check-pi',{waitUntil:'domcontentloaded'})
    await page.getByText('已整理资料。',{exact:true}).first().waitFor()
    const summary=page.getByText(/查阅\s*2\s*项/).first()
    await summary.click()
    const group=page.getByText(/已查阅\s*2\s*项/).first()
    if(await group.isVisible())await group.click()
    const links=page.getByTestId('knowledge-tool-citation')
    const visit=async (name,body)=>{
      const link=links.filter({hasText:name})
      await link.waitFor()
      assert.equal(await link.count(),1)
      await link.click()
      await byId('passage').filter({hasText:body}).first().waitFor()
      await page.keyboard.press('Escape')
      await dialog.waitFor({state:'hidden'})
    }
    await page.getByText(/查阅原文/).first().click()
    await visit('归途','有人在摇铃')
    await page.getByText(/检索知识库\s*·\s*写法/).first().click()
    await visit('夜谈','掌柜掩了账册')
    await visit('风雨','铜壶滴漏')
    assert.equal(await links.filter({hasText:'无效引用'}).count(),0)
    assert.equal(await links.filter({hasText:/线索.*风雨/}).count(),1)
    report.checks.push('native-outline-verified-craft-and-synthesis-links')
    return
  }
  if(process.env.NATSUM_KNOWLEDGE_UI==='citation'){
    await page.goto(info.origin+'/?session=check-pi',{waitUntil:'domcontentloaded'})
    await page.getByText('旧表的原文',{exact:true}).first().waitFor()
    const cite=page.getByText('旧表的原文',{exact:true}).first()
    await page.screenshot({path:path.join(output,'knowledge-message.png')})
    if(process.env.NATSUM_BROWSER_DEBUG)console.log("anchor",await cite.evaluate(el=>el.parentElement.outerHTML.slice(0,700)))
    await cite.click()
    await byId('passage').filter({hasText:'旧表的轮廓'}).first().waitFor({timeout:5000})
    assert(!page.url().includes('#natsum-source-'))
    report.checks.push('knowledge-native-message-citation')
    await page.keyboard.press('Escape')
    await dialog.waitFor({state:'hidden'})
    const source=page.getByRole('link',{name:'整篇来源',exact:true}).first()
    assert.match(await source.getAttribute('href'),/^#natsum-source-[a-f0-9]{32}$/)
    await source.click()
    await byId('passage').filter({hasText:'旧表的轮廓'}).first().waitFor({timeout:5000})
    assert(!page.url().includes('#natsum-source-'))
    report.checks.push('knowledge-native-whole-source')
    await page.keyboard.press('Escape')
    await dialog.waitFor({state:'hidden'})
    await page.getByText(/查阅\s*1\s*项/).first().click({timeout:4000})
    const row=page.getByText(/检索知识库\s*·\s*旧表/).first()
    await row.click({timeout:3000})
    const link = page.locator('a[href^="#natsum-source-"]').filter({hasText:/旧表/}).filter({hasNotText:/原文/}).first()
    await link.waitFor({timeout:3000})
    await page.screenshot({path:path.join(output,'knowledge-tool.png')})
    await link.click()
    await byId('passage').filter({hasText:'旧表的轮廓'}).first().waitFor({timeout:5000})
    report.checks.push('knowledge-native-tool-citation')
    return
  }
  await open()
  if(process.env.NATSUM_KNOWLEDGE_UI==='terms'){
    await byId('source').first().waitFor()
    const search=byId('search')
    await search.fill('Variable Rain Scale 收工后如何收放')
    await search.press('Enter')
    for(const probe of ['倒置晾干五分钟','(VRS)']){
      const hit=byId('hit').filter({hasText:probe}).first()
      await hit.waitFor({timeout:5500})
      if(probe.includes('分钟'))assert.match(await hit.innerText(),/线索/)
      await hit.click()
      await dialog.locator('[data-testid=knowledge-passage][aria-current=true]').filter({hasText:probe}).waitFor()
      await byId('back').click()
    }
    report.checks.push('alternate-name-definition-and-lead-open-in-source')
    const question='根据北门移交录，接管渡船的单位什么时候检查闸板？'
    await search.fill(question)
    await search.press('Enter')
    const linked=byId('hit').filter({hasText:'周二清早'}).first()
    await linked.waitFor({timeout:5500})
    assert.match(await linked.innerText(),/线索/)
    assert((await byId('hit').allInnerTexts()).slice(0,3).some(s=>s.includes('周二清早')))
    await linked.click()
    await dialog.locator('[data-testid=knowledge-passage][aria-current=true]').filter({hasText:'周二清早'}).waitFor()
    await byId('back').click()
    assert.equal(await search.inputValue(),question)
    report.checks.push('cross-document-name-passage-and-return-to-query')
    return
  }
  if(process.env.NATSUM_KNOWLEDGE_UI==='partial'){
    await byId('source').nth(1).waitFor()
    const search=byId('search')
    await search.fill('潮位')
    await search.press('Enter')
    const warning=byId('results').getByRole('status')
    await warning.filter({hasText:'部分索引不可用'}).waitFor({timeout:6000})
    const hit=byId('hit')
    assert.equal(await hit.count(),1)
    await hit.click()
    await byId('passage').filter({hasText:'超过石阶'}).first().waitFor()
    await byId('back').click()
    for(const choice of ['文风','拓展']){
      await dialog.getByRole('button',{name:'检索方式'}).click()
      await page.getByRole('menuitem',{name:choice,exact:true}).click()
      await byId(choice==='文风'?'style-metrics':'evidence').first().waitFor({timeout:5500})
      await warning.filter({hasText:'部分索引不可用'}).waitFor({timeout:4500})
      assert.equal(await warning.filter({hasText:'部分索引不可用'}).count(),1)
      assert.doesNotMatch(await byId('results').innerText(),/潮位残页|没有找到相关段落/)
    }
    await dialog.getByRole('button',{name:'清除',exact:true}).click()
    await byId('source').filter({hasText:'残页'}).getByRole('checkbox').click()
    await search.fill('潮位')
    await search.press('Enter')
    await byId('evidence').first().waitFor()
    assert.equal(await warning.filter({hasText:'部分索引不可用'}).count(),0)
    report.checks.push('one-shard-unavailable-reopen-style-explore-and-rescope')
    return
  }
  if(process.env.NATSUM_KNOWLEDGE_UI==='return'){
    const rows=byId('source')
    await rows.nth(79).waitFor()
    await rows.nth(79).scrollIntoViewIfNeeded()
    await rows.nth(88).waitFor()
    const button=rows.nth(88).locator('button[data-source-id]')
    await button.scrollIntoViewIfNeeded()
    const selected=await button.getAttribute('data-source-id')
    const top=await button.evaluate(e=>e.parentElement.parentElement.scrollTop)
    assert(top>0)
    await button.click()
    await byId('passage').filter({hasText:'记录画线和凿榫'}).first().waitFor()
    await byId('back').click()
    await page.waitForFunction((id)=>document.activeElement?.dataset.sourceId===id,selected)
    assert(Math.abs(await button.evaluate(e=>e.parentElement.parentElement.scrollTop)-top)<5)
    const mode=async label=>{
      await dialog.getByRole('button',{name:'检索方式'}).click()
      await page.getByRole('menuitem',{name:label,exact:true}).click()
    }
    await mode('文风')
    await byId('craft').waitFor()
    // Type through the browser, not fill(): the first keystroke replaces the
    // results with the source list and must not refocus its old return row.
    const search=byId('search')
    await search.click()
    for(const word of ['木','作','榫','卯'])await page.keyboard.insertText(word)
    assert.equal(await search.inputValue(),'木作榫卯')
    assert(await search.evaluate(e=>e===document.activeElement))
    await search.clear()
    await mode('文风')
    await byId('craft').waitFor()
    await mode('章节范围')
    await byId('start').fill('1')
    await byId('end').fill('1')
    await byId('end').press('Enter')
    await byId('style-metrics').waitFor()
    await byId('draft-toggle').click()
    const draft='✏️ 待校订。榫口有些偏斜，师傅不说话，只将墨斗放下。'
    await byId('draft').fill(draft)
    const collapse=async()=>dialog.getByRole('button',{name:'收起',exact:true}).click()
    await collapse()
    await byId('add').click()
    await page.getByRole('menuitem',{name:'新建笔记',exact:true}).click()
    await byId('title').fill('现场补记')
    await dialog.getByLabel('正文',{exact:true}).fill('第一章 补记\n师傅重新量过一遍榫头。')
    await dialog.getByRole('button',{name:'保存',exact:true}).click()
    const check=async()=>{
      await byId('draft-toggle').click()
      assert.equal(await byId('draft').inputValue(),draft)
      assert.match(await byId('range-summary').innerText(),/第\s*1\s*章/)
    }
    await check()
    await collapse()
    await dialog.getByText('97 个来源',{exact:true}).waitFor()
    // Hold a genuine comparison result after the host has computed it. A
    // file import changes the shelf without remounting the current editor.
    const gate=()=>{let open;const promise=new Promise(r=>{open=r});return {promise,open}}
    const captured=gate(),resume=gate(),finished=gate()
    const until=async g=>{
      let timer
      try{
        return await Promise.race([g.promise,new Promise((_,reject)=>{
          timer=setTimeout(()=>reject(Error('shelf refresh gate timed out')),20000)
        })])
      }finally{clearTimeout(timer)}
    }
    let held=false
    const hold=async route=>{
      const payload=route.request().postDataJSON()
      if(held||payload.op!=='search')return route.fallback()
      held=true
      try{
        const response=await route.fetch()
        captured.open(await response.json())
        await resume.promise
        // Aborting the old fetch may have closed the route already.
        await route.fulfill({response}).catch(()=>{})
      }finally{finished.open()}
    }
    await page.route('**/natsum/knowledge',hold)
    try{
      await search.press('Enter')
      assert((await until(captured)).value?.craft?.draftStats)
      await byId('files').setInputFiles({name:'量具.txt',mimeType:'text/plain',buffer:Buffer.from('第一章 量具\n三把曲尺。')})
      await dialog.getByText('98 个来源',{exact:true}).waitFor()
      if(!await rows.filter({hasText:'量具'}).count())await rows.nth(79).scrollIntoViewIfNeeded()
      await rows.filter({hasText:'量具'}).first().waitFor()
      await dialog.getByRole('button',{name:'检索',exact:true}).waitFor({timeout:4000})
      resume.open()
      await until(finished)
      await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))))
      assert.equal(await byId('results').count(),0)
      assert.equal(await byId('study-back').count(),0)
      assert(await rows.filter({hasText:'量具'}).first().isVisible())
    }finally{
      resume.open()
      await page.unroute('**/natsum/knowledge',hold)
    }
    await check()
    await byId('compare').click()
    await byId('contrast').waitFor()
    report.checks.push('source-89-restored-with-focus','draft-and-scope-survive-note-and-import')
    report.checks.push('source-return-continuous-input','discard-late-result-after-live-import')
    return
  }
  if(process.env.NATSUM_KNOWLEDGE_UI==='semantic'){
    await byId('source').nth(2).waitFor()
    await byId('search').fill('白光穿过三棱镜以后为何出现彩色光带？')
    await byId('search').press('Enter')
    const lead=byId('hit').filter({hasText:'glass prism'}).first()
    await lead.waitFor()
    assert.match(await lead.innerText(),/线索\s*·/)
    await dialog.screenshot({path:path.join(output,'knowledge-lead.png')})
    await lead.click()
    await byId('passage').filter({hasText:'each wavelength refracts'}).first().waitFor()
    await byId('back').click()
    assert.equal(await byId('search').inputValue(),'白光穿过三棱镜以后为何出现彩色光带？')
    report.checks.push('verified-plugin-cross-language-indirect-click-and-back')
    return
  }
  if(process.env.NATSUM_KNOWLEDGE_UI==='background'){
    await byId('create').click()
    await byId('title').fill('船厂小记')
    await byId('title').press('Enter')
    const stop=dialog.getByRole('button',{name:'取消上传',exact:true})
    const rows=byId('source')
    const choose=async files=>{
      await byId('add').click()
      const picking=page.waitForEvent('filechooser')
      await page.getByRole('menuitem',{name:'导入文件',exact:true}).click()
      await (await picking).setFiles(files)
    }
    const samples=stem=>Array.from({length:12},(_,i)=>({
      name:stem+i+'.txt',mimeType:'text/plain',buffer:Buffer.from(stem+'第'+i+'日，检查船坞。')
    }))
    // Pause an actual request at the browser boundary. The host still
    // handles every upload, job and cancellation, with a real SQLite shelf.
    let phase=0,handed=0
    const gate=()=>{let open;const promise=new Promise(r=>{open=r});return {promise,open}}
    const pending=gate(),resume=gate(),poll=gate(),finish=gate(),stopped=gate()
    const cancels=new Set()
    await page.route('**/natsum/knowledge',async route=>{
      const payload=route.request().postDataJSON()
      if(payload.op==='endUpload' && ++handed===3){
        pending.open()
        await resume.promise
      }
      if(payload.op==='job' && phase===1){
        poll.open()
        await finish.promise
      }
      if(payload.op==='cancel'){
        cancels.add(payload.job)
        if(cancels.size===8)stopped.open()
      }
      await route.fallback().catch(()=>{})
    })
    const until=g=>Promise.race([g.promise,new Promise((_,reject)=>{
      const clock=setTimeout(()=>reject(Error('transfer gate timed out '+phase+' '+handed)),30000)
      g.promise.then(()=>clearTimeout(clock))
    })])
    try{
      await choose(samples('第一组'))
      await until(pending)
      await stop.waitFor()
      await page.keyboard.press('Escape')
      await dialog.waitFor({state:'hidden'})
      await open()
      await stop.waitFor()
      assert.equal(cancels.size,0)
      resume.open()
      await stop.waitFor({state:'hidden'})
      await rows.nth(11).waitFor()
      assert.equal(await rows.count(),12)
      assert.equal(handed,12)
      phase=1
      const next=samples('第二组')
      next[0]={name:'入坞.jsonl',mimeType:'application/x-ndjson',
        buffer:Buffer.from(Array.from({length:13000},(_,i)=>JSON.stringify({title:'入坞'+i,
          text:'入坞记录'+i+'号，'+'水位。'.repeat(74)})).join('\n'))}
      await choose(next)
      await until(poll)
      await stop.click()
      await until(stopped)
      finish.open()
      await stop.waitFor({state:'hidden',timeout:30000})
      assert.equal(cancels.size,8)
      assert.equal(handed,20)
      await dialog.getByText(/第一组11/).first().waitFor()
      assert.equal(await rows.filter({hasText:'第一组'}).count(),12)
      assert.equal(await rows.filter({hasText:/第二组(?:8|9|10|11)/}).count(),0)
      report.checks.push('close-reopen-live-import','stop-8-outstanding-keep-first-12')
    }finally{resume.open();finish.open()}
    return
  }
  if(process.env.NATSUM_KNOWLEDGE_UI==='batch'){
    await byId('create').click()
    await byId('title').fill('海岸测记')
    await byId('title').press('Enter')
    await byId('add').click()
    const selection=page.waitForEvent('filechooser')
    await page.getByRole('menuitem',{name:'导入文件',exact:true}).click()
    const chooser=await selection
    const files=Array.from({length:513},(_,i)=>({
      name:'测记'+i+'.txt',mimeType:'text/plain',
      buffer:Buffer.from('泊位第'+i+'号。'+(i===512?'银色潮标':'木质潮标'))
    }))
    // A worker-side error older than the last 20 jobs must remain visible.
    files.splice(1,0,{name:'缺页.docx',mimeType:'application/octet-stream',buffer:Buffer.from('invalid')})
    await chooser.setFiles(files)
    const rows=byId('source')
    await rows.first().waitFor({timeout:120000})
    await dialog.getByText(/缺页\.docx/).first().waitFor()
    for(let i=79;i<513;i+=80){
      await rows.nth(i).scrollIntoViewIfNeeded()
      await rows.nth(i+1).waitFor()
    }
    assert.equal(await rows.count(),513)
    assert.equal(new Set(await rows.locator('button[data-source-id]').evaluateAll(
      items=>items.map(item=>item.dataset.sourceId))).size,513)
    await byId('search').fill('银色潮标')
    await byId('search').press('Enter')
    await byId('hit').first().waitFor()
    await byId('hit').first().click()
    await byId('passage').filter({hasText:'泊位第512号'}).first().waitFor()
    report.checks.push('knowledge-bounded-513-files-and-early-worker-error')
    return
  }
  if(process.env.NATSUM_KNOWLEDGE_UI==='boundary'){
    await byId('create').click()
    await byId('title').fill('沿岸日记'.repeat(50))
    await byId('title').press('Enter')
    await byId('add').waitFor()
    await byId('add').click()
    const selection=page.waitForEvent('filechooser')
    await page.getByRole('menuitem',{name:'导入文件',exact:true}).click()
    const chooser=await selection
    const record={title:'河岸信笺',chapter:1,text:'甲'.repeat(759)+'铜火漆'+'乙'.repeat(180)}
    await chooser.setFiles({ name:'沿岸.jsonl',mimeType:'application/x-ndjson',
      buffer:Buffer.from(JSON.stringify(record)+'\n') })
    await byId('source').first().waitFor({timeout:25000})
    await byId('search').fill('铜火漆')
    await dialog.getByRole('button',{name:'检索方式'}).click()
    await page.getByRole('menuitem',{name:'原句',exact:true}).click()
    const match=byId('hit')
    await match.first().waitFor()
    assert.equal(await match.count(),1)
    assert.equal(await match.locator('mark').innerText(),'铜火漆')
    await match.click()
    const marks=byId('passage').locator('mark')
    await marks.nth(1).waitFor()
    assert.deepEqual(await marks.allInnerTexts(),['铜','火漆'])
    const bodyPane=dialog.locator('[aria-label="原文"][tabindex="0"]')
    await page.setViewportSize({width:390,height:510})
    const prevOffset=await bodyPane.evaluate(el=>{
      el.scrollTop=156
      return el.scrollTop
    })
    assert(prevOffset>0)
    await dialog.getByRole('button',{name:'目录',exact:true}).click()
    await dialog.locator('[aria-label="目录"][tabindex="0"] button').first().waitFor()
    await dialog.getByRole('button',{name:'正文',exact:true}).click()
    await marks.nth(1).waitFor()
    assert.equal(await bodyPane.evaluate(el=>el.scrollTop),prevOffset)
    report.checks.push('outline-back-keeps-reading-offset')
    await byId('back').click()
    await dialog.getByRole('button',{name:'清除',exact:true}).click()
    await page.setViewportSize({width:320,height:568})
    await dialog.getByRole('button',{name:'检索方式'}).click()
    await page.getByRole('menuitem',{name:'文风',exact:true}).click()
    await byId('draft-toggle').click()
    await byId('draft').fill('河面忽地暗了下来。')
    await dialog.getByRole('button',{name:'检索方式'}).click()
    await page.getByRole('menuitem',{name:'章节范围',exact:true}).click()
    await byId('start').fill('1')
    for(const [width,height] of [[320,568],[780,360],[390,730]]){
      await page.setViewportSize({width,height})
      await page.waitForTimeout(175)
      await dialog.screenshot({path:path.join(output,'knowledge-editor-'+width+'.png')})
      const metrics=await dialog.evaluate(el=>{
        const rect=el.getBoundingClientRect(),btn=el.querySelector('[data-testid="knowledge-compare"]').getBoundingClientRect()
        return [el.scrollWidth-el.clientWidth,el.scrollHeight-el.clientHeight,rect.right-innerWidth,rect.bottom-innerHeight,btn.bottom-rect.bottom]
      })
      assert.ok(metrics.every(n=>n<3),String(metrics))
    }
    await byId('start').press('Enter')
    await byId('range-summary').waitFor()
    assert.equal(await byId('draft').inputValue(),'河面忽地暗了下来。')
    await byId('compare').click()
    await byId('contrast').waitFor()
    report.checks.push('single-add-button-native-chooser-adjacent-quote-320-780-390')
    await byId('draft-toggle').click()
    await page.setViewportSize({width:780,height:360})
    await byId('files').setInputFiles(Array.from({length:5},(_,i)=>({
      name:'残页'+i+'.docx',mimeType:'application/octet-stream',buffer:Buffer.from('invalid archive '+i)
    })))
    const tasks=dialog.getByRole('region',{name:'导入任务'})
    const failures=tasks.getByRole('button',{name:'5 份未导入'})
    await failures.waitFor()
    assert.equal(await failures.getAttribute('aria-expanded'),'false')
    assert.equal(await dialog.getByRole('alert').count(),0)
    await failures.click()
    const lastClose=tasks.getByRole('button',{name:'关闭',exact:true}).nth(4)
    await lastClose.scrollIntoViewIfNeeded()
    assert(await lastClose.evaluate(el=>{
      const r=el.getBoundingClientRect()
      return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))
    }))
    await failures.click()
    assert.equal(await failures.getAttribute('aria-expanded'),'false')
    await byId('range-summary').click()
    await byId('start').waitFor()
    assert.equal(await byId('draft').inputValue(),'河面忽地暗了下来。')
    const compare=byId('compare')
    for(const width of [780,320]){
      await page.setViewportSize({width,height:360})
      await compare.click({trial:true,timeout:3000})
      const usable=await compare.evaluate(el=>{
        const rect=el.getBoundingClientRect(),dialog=el.closest('[role=dialog]')
        const bounds=dialog.getBoundingClientRect()
        return rect.top>=bounds.top && rect.bottom<=bounds.bottom && rect.bottom<=innerHeight &&
          el.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2)) &&
          dialog.scrollHeight<=dialog.clientHeight+2 && dialog.scrollWidth<=dialog.clientWidth+2
      })
      await dialog.screenshot({path:path.join(output,'knowledge-short-'+width+'.png')})
      assert(usable,'compare clipped by import tasks at '+width+'x360')
    }
    await dialog.screenshot({path:path.join(output,'knowledge-short-tasks.png')})
    await compare.click()
    await byId('contrast').waitFor()
    report.checks.push('five-individual-import-failures-compare-visible-and-clickable-780-320')
    await page.setViewportSize({width:320,height:300})
    await dialog.getByRole('button',{name:'管理知识库'}).click()
    await page.getByRole('menuitem',{name:'删除知识库'}).click()
    const remove=dialog.getByRole('button',{name:'删除',exact:true})
    const usable=el=>{
      const rect=el.getBoundingClientRect(),bounds=el.closest('[role=dialog]').getBoundingClientRect()
      return rect.top>=bounds.top && rect.bottom<=bounds.bottom &&
        el.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2))
    }
    await remove.waitFor()
    assert(await remove.evaluate(usable))
    const confirmedName=dialog.locator('p[title]')
    assert.equal(await confirmedName.getAttribute('title'),'沿岸日记'.repeat(50))
    assert(await confirmedName.evaluate(el=>el.clientHeight<=parseFloat(getComputedStyle(el).lineHeight)*3+1 &&
      el.scrollHeight>el.clientHeight))
    assert(await dialog.getByText('1 个来源',{exact:true}).isVisible())
    await dialog.screenshot({path:path.join(output,'knowledge-confirm-320.png')})
    await dialog.getByRole('button',{name:'取消',exact:true}).click()
    await byId('add').click()
    await page.getByRole('menuitem',{name:'新建笔记'}).click()
    await byId('title').fill('航标')
    await dialog.getByRole('textbox',{name:'正文'}).fill('灯塔亮起了。'.repeat(40))
    const save=dialog.getByRole('button',{name:'保存',exact:true})
    assert(await save.evaluate(usable))
    await dialog.screenshot({path:path.join(output,'knowledge-note-320.png')})
    await byId('back').click()
    report.checks.push('confirm-200-and-long-note-buttons-visible-320x300')
    return
  }
  if(process.env.NATSUM_KNOWLEDGE_UI==='study'){
    const mode=async label=>{
      await dialog.getByRole('button',{name:'检索方式'}).click()
      await page.getByRole('menuitem',{name:label,exact:true}).click()
    }
    const capture=async name=>{
      await page.waitForFunction(()=>!document.querySelector('[data-testid="knowledge-dialog"]')?.getAnimations().some(a=>a.playState==='running'))
      const metrics=await dialog.evaluate(el=>[el.scrollWidth-el.clientWidth,el.getBoundingClientRect().right-innerWidth])
      assert.ok(metrics.every(px=>px<3),String(metrics))
      await page.mouse.move(3,3)
      await page.waitForTimeout(230)
      await dialog.screenshot({path:path.join(output,'knowledge-'+name+'.png')})
    }
    await byId('create').click()
    await byId('title').fill('河湾笔记')
    await byId('title').press('Enter')
    const echo='青砖墙下的河水漫过了第三道石阶'
    await byId('files').setInputFiles([
      {name:'渡口.txt',mimeType:'text/plain',buffer:Buffer.from('第一章 石阶\n'+echo+'。她支起船桨，沿着芦苇找过去。“水位又涨了。”船工摇头道，“水尺快看不见了。”\n第二章 寄信\n密封的信交给了西岭来的邮差。')},
      {name:'巡查.jsonl',mimeType:'application/x-ndjson',buffer:Buffer.from(JSON.stringify({id:'n1',title:'雨情记录',chapter:1,text:'水尺的红色刻线沉入水下。河水抵达第三道石阶时，渡口暂停行船，由船工通知村口的来人。“还有船么？”那人问。船工指了指水尺：“明早再来吧。”'})+'\n')},
    ])
    await byId('source').nth(1).waitFor({timeout:25000})
    await capture('sources')
    await byId('add').click()
    for(const name of ['导入文件','导入文件夹','联网收集','新建笔记'])
      assert.equal(await page.getByRole('menuitem',{name,exact:true}).count(),1)
    await page.getByRole('menuitem',{name:'联网收集',exact:true}).click()
    await byId('web-query').waitFor()
    assert.equal(await page.getByRole('dialog').count(),1)
    await capture('research')
    await byId('back').click()
    await mode('文风')
    await byId('craft').waitFor()
    await mode('章节范围')
    await byId('start').fill('1')
    await byId('end').fill('1')
    await byId('end').press('Enter')
    const sample=await byId('style-metrics').innerText()
    await byId('range-summary').click()
    await byId('start').press('Enter')
    await byId('range-summary').waitFor()
    assert.equal(await byId('style-metrics').innerText(),sample)
    await byId('draft-toggle').click()
    const draft='🌧️ 头天晚上，'+echo+'。她朝对岸望了一眼。'
    await byId('draft').fill(draft)
    await byId('compare').click()
    await byId('contrast').waitFor()
    const stats=byId('contrast').locator('tbody tr')
    const value=async (label)=>stats.filter({hasText:label}).locator('td').first().innerText()
    assert(sample.includes(await value('句长中位数')),sample)
    assert(sample.includes(await value('引语占比')),sample)
    assert.equal(await byId('hit').count(),0)
    await byId('overlap-source').first().waitFor()
    assert.doesNotMatch(await byId('results').innerText(),/西岭|寄信/)
    await capture('contrast')
    await byId('overlap-source').first().click()
    await byId('passage').first().waitFor()
    assert.ok((await byId('passage').locator('mark').first().innerText()).includes(echo))
    await byId('back').click()
    await byId('overlap-draft').first().click()
    assert.equal(await byId('draft').inputValue(),draft)
    await page.waitForFunction((expect)=>{
      const el=document.querySelector('[data-testid=knowledge-draft]')
      return el && el.value.slice(el.selectionStart,el.selectionEnd).includes(expect)
    },echo)
    await dialog.getByRole('button',{name:'收起',exact:true}).click()
    await byId('examples').click()
    await byId('example').first().waitFor()
    await capture('examples')
    await byId('example').first().click()
    await byId('passage').locator('mark').first().waitFor()
    await byId('back').click()
    await byId('aspect-sequences').click()
    const section = await byId('aspect-sequences').getAttribute('aria-controls')
    assert(section)
    const example=page.locator('[id="'+section+'"]').getByTestId('knowledge-example').first()
    await example.waitFor()
    const passage=await example.locator('span').last().innerText()
    await capture('sequence')
    await example.click()
    assert.equal(await byId('passage').locator('mark').first().innerText(),passage)
    await byId('back').click()
    await byId('draft-toggle').click()
    const secondDraft="🌧️ 头天晚上，她把风灯挂在了旧门边。几声橹响，船篷上落下雨点。清晨她从木箱里取出风灯，沿着石板路去了渡口。"
    await byId('draft').fill(secondDraft)
    await byId('compare').click()
    await byId('guidance').click()
    const locations=byId('draft-link')
    assert.equal(await locations.count(),2)
    await capture('revision')
    for(const [index,expected] of [[1,'从木箱里取出风灯'],[0,'把风灯挂在了旧门边']]){
      const link=locations.nth(index)
      const title=await link.getAttribute('title')
      assert(title.includes(expected),title)
      await link.focus()
      const before=await byId('results').evaluate(el=>el.scrollTop)
      await link.press('Enter')
      const editor=byId('draft')
      await editor.waitFor()
      assert.equal(await editor.inputValue(),secondDraft)
      await page.waitForFunction(expect=>{
        const field=document.querySelector('[data-testid=knowledge-draft]')
        return field?.value.slice(field.selectionStart,field.selectionEnd)===expect
      },title)
      await dialog.getByRole('button',{name:'收起',exact:true}).click()
      assert(await link.evaluate(el=>el===document.activeElement),'draft locator lost keyboard focus')
      assert.equal(await byId('results').evaluate(el=>el.scrollTop),before)
    }
    report.checks.push('draft-action-links-use-codepoint-offsets-and-restore-focus')
    await byId('search').fill('河水 石阶 水尺')
    await mode('拓展')
    await byId('evidence').first().waitFor()
    await byId('follow-up').first().waitFor()
    await capture('synthesis')
    await byId('evidence').first().click()
    await byId('passage').locator('mark').first().waitFor()
    await byId('back').click()
    await byId('follow-up').first().click()
    await byId('study-back').click()
    assert.match(await byId('range-summary').innerText(),/第\s*1\s*章/)
    assert.equal(await byId('end').count(),0)
    assert.equal(await byId('search').inputValue(),'河水 石阶 水尺')
    await page.setViewportSize({width:390,height:780})
    await byId('synthesis').waitFor()
    await capture('synthesis-narrow')
    await mode('文风')
    await byId('craft').waitFor()
    await capture('craft-narrow')
    await byId('use').click()
    await dialog.waitFor({state:'hidden'})
    await open()
    await byId('range-summary').click()
    await byId('end').waitFor()
    assert.equal(await byId('start').inputValue(),'1')
    assert.equal(await byId('end').inputValue(),'1')
    await dialog.getByRole('button',{name:'移除章节范围'}).click()
    await byId('use').click()
    await dialog.waitFor({state:'hidden'})
    await open()
    await byId('source').first().waitFor()
    assert.equal(await byId('end').count(),0)
    report.checks.push('study-range-compare-overlap-examples-evidence-follow-return-390-bind')
    return
  }
  await byId('create').click()
  await byId('title').fill('海港纪事')
  await byId('title').press('Enter')
  await byId('files').setInputFiles([
    { name:'港口.txt', mimeType:'text/plain', buffer:Buffer.from('第一章 旧钟\n林潭收到青铜钥匙，交给守塔人。\n第二章 信笺\n旧钟敲了三下。') },
    { name:'航海.md', mimeType:'text/markdown', buffer:Buffer.from('# 外海\n远航船靠在青铜码头。') },
  ])
  const sources = byId('source')
  await sources.nth(1).waitFor({timeout:25000})
  await byId('search').fill('青铜钥匙')
  await byId('search').press('Enter')
  const hit=byId('hit').filter({hasText:'守塔人'}).first()
  await hit.waitFor()
  assert.equal(await hit.locator('mark').first().innerText(),'青铜钥匙')
  await hit.click()
  assert.equal(await byId('passage').locator('mark').first().innerText(),'青铜钥匙')
  await byId('passage').filter({hasText:'守塔人'}).first().waitFor()
  await page.screenshot({path:path.join(output,'knowledge-passage.png')})
  await byId('back').click()
  await byId('search').clear()
  for(const name of ['文风','时间线','自动']){
    await dialog.getByRole('button',{name:'检索方式'}).click()
    await page.getByRole('menuitem',{name,exact:true}).first().click()
    if(name==='自动')continue
    if(name==='文风'){
      assert.match(await byId('style').innerText(),/句长中位数.*|引语/)
      await byId('passages').click()
    }
    await byId('hit').first().waitFor()
    await dialog.getByRole('button',{name:'清除',exact:true}).click()
  }
  await byId('settings').click()
  await byId('engines').waitFor()
  assert.match(await byId('engines').innerText(), /自动选择/)
  await page.screenshot({path:path.join(output,'knowledge-engine.png')})
  await byId('back').click()
  await byId('use').click()
  await dialog.waitFor({state:'hidden'})
  await open()
  await dialog.getByText('海港纪事',{exact:true}).waitFor()
  await dialog.getByRole('button',{name:'停止引用'}).waitFor()
  assert.ok((await dialog.innerText()).includes('海港纪事'))
  await page.setViewportSize({width:390,height:780})
  await page.waitForFunction(()=>document.getAnimations().filter(a=>a.effect?.target?.dataset?.testid==="knowledge-dialog").every(a=>a.playState!=="running"))
  const fit=await dialog.evaluate(d=>{const rect=d.getBoundingClientRect(),css=getComputedStyle(d);return {client:d.clientWidth,scroll:d.scrollWidth,x:rect.x,r:rect.right,w:innerWidth,css:[css.width,css.minWidth,css.maxWidth,css.transform],className:d.className}})
  assert.ok(fit.scroll<=fit.client+2)
  await page.screenshot({path:path.join(output,'knowledge-narrow.png')})
  assert.ok(fit.x>=8&&fit.r<=fit.w-8)
  await page.mouse.move(5,5)
  await page.keyboard.press('Escape')
  await dialog.waitFor({state:'hidden'})
  report.checks.push('knowledge-library-import-search-open-bind')
}
