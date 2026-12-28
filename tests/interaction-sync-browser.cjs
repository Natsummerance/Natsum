// Delays the real owner responses without rewriting any event, ACK or snapshot.
const { chromium } = require('../frontend/gloom-app/node_modules/playwright-core')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { origin, session, requestId, scenario, report } = JSON.parse(process.argv[2])

async function main() {
  const browser = await chromium.launch({executablePath:process.env.NATSUM_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless:true, args:['--disable-background-networking','--no-proxy-server','--disable-crashpad-for-testing','--disable-breakpad']})
  const page = await browser.newPage({viewport:{width:1280,height:844}, locale:'zh-CN', serviceWorkers:'block'})
  const errors=[], seen=[], submissions=[]
  if (report) fs.mkdirSync(report,{recursive:true})
  const capture=async suffix=>{
    if(report)await page.screenshot({path:path.join(report,scenario+'-'+suffix+'.png'),timeout:2500}).catch(()=>{})
  }
  const params={op:'snapshot',sessionId:session,watch:true}
  const peer=async (method,data)=>{
    const r=await page.request.post(origin+'/natsum-files/v1/natsum/'+method,
      {headers:{'Origin':origin,'X-Natsum-Intent':'1'},data})
    assert(r.ok(),method+' '+r.status())
    return (await r.json()).value
  }
  try{
    page.setDefaultTimeout(14000)
    page.on('pageerror',e=>errors.push(e.message))
    await page.route('**/*',async route=>{
      if(new URL(route.request().url()).origin!==origin)return route.abort()
      const uri=route.request().url()
      if(uri.endsWith('/question')||uri.endsWith('/approval'))submissions.push(route.request().postDataJSON().id)
      if(scenario==='parallel'&&uri.endsWith('/question')&&submissions.length===1)return route.abort('failed')
      if(uri.endsWith('/runs') && route.request().method()==='POST'){
        const cmd=route.request().postDataJSON()
        if(cmd.op==='events'&&cmd.requestId===requestId){
          seen.push(cmd.after)
          if(scenario==='disconnect'&&seen.length===1){
            // Interrupt the subscription after the blocking card has actually mounted.
            await page.locator('[data-elicitation-dialog-card]:visible').first().waitFor()
            return route.abort('connectionreset')
          }
        }
      }
      await route.continue()
    })
    await page.addInitScript(({session,requestId,scenario})=>{
      const fetchOriginal=window.fetch.bind(window)
      const trace=window.timingProbe={reads:0,cards:0,watching:0}
      new MutationObserver(entries=>{
        for(const e of entries)for(const node of e.addedNodes)
          if(node instanceof Element && (node.matches('[data-elicitation-dialog-card]')||node.querySelector('[data-elicitation-dialog-card]')))trace.cards++
      }).observe(document,{childList:true,subtree:true})
      window.fetch=async (url,options)=>{
        const response=await fetchOriginal(url,options)
        if(!String(url).endsWith('/runs')||!options?.body)return response
        const p=JSON.parse(options.body)
        if(p.op==='snapshot'&&p.sessionId===session&&p.watch){
          if(p.requestId===requestId)trace.watching++
          if(trace.blockOldSnapshot&&p.requestId===requestId){
            const {value}=await response.clone().json()
            if(value?.runs?.some(r=>r.requestId===requestId))await trace.snapshotGate
          }
          if(trace.waitForLate && !trace.releaseLate){
            const {value}=await response.clone().json()
            if(value?.pendingQuestions?.length)await new Promise(resolve=>{trace.releaseLate=resolve})
          }
          trace.reads++
        }
        if(p.op==='events'&&p.requestId===requestId)trace.attached=true
        if(p.op==='events'&&p.requestId===requestId&&scenario==='terminal'){
          // Deliver all original bytes up to and including the committed run_end.
          const text=await response.text()
          const lines=text.split('\n')
          const boundary=lines.findIndex(line=>line&&JSON.parse(line).kind==='run_end')
          if(boundary<0||JSON.parse(lines[boundary+1]).kind!=='done')throw Error('No terminal pair')
          const prefix=new TextEncoder().encode(lines.slice(0,boundary+1).join('\n')+'\n')
          return new Response(new ReadableStream({
            start(controller){controller.enqueue(prefix)},
            cancel(){trace.released=true},
          }),{headers:response.headers})
        }
        if(p.op==='events'&&p.requestId===requestId&&['held','expired','replaced'].includes(scenario)){
          if(!trace.gate)trace.gate=new Promise(resolve=>{trace.releaseEvents=resolve})
          // Simulate a connection whose headers arrive but transport stalls.
          // Let the same response resume later, including the earlier question_end.
          await Promise.race([trace.gate,new Promise(resolve=>options.signal?.addEventListener('abort',resolve,{once:true}))])
          trace.released=options.signal?.aborted
        }
        return response
      }
    }, {session,requestId,scenario})
    await page.goto(origin+'/?session='+session,{waitUntil:'domcontentloaded'})
    const card=page.locator('[data-elicitation-dialog-card]:visible').first()
    const option=card.getByRole('option').filter({hasText:'只选本项'})
    const stop=page.getByTestId('v4-stop').filter({visible:true}).last()
    await option.waitFor()
    assert.equal(await card.getByRole('button',{name:/上一题|下一题/}).count(),0)
    assert.equal(await card.getByText('1 / 1',{exact:true}).count(),0)
    const submit=card.getByRole('button',{name:'提交',exact:true})
    assert.match(await submit.getAttribute('aria-description'),/Tab/)
    assert.doesNotMatch(await card.innerText(),/使用 Tab/)
    await page.waitForFunction(()=>window.timingProbe.attached)
    const before=await peer('runs',params)
    assert.equal(before.pendingQuestions.length,1)
    const first=before.pendingQuestions[0]
    const ownerCount=seen.length
    assert(ownerCount>0)
    const choose=async (id)=>{
      const reply=page.waitForResponse(r=>r.url().endsWith('/question'))
      await option.click()
      const r=await reply
      assert.equal(r.request().postDataJSON().id,id)
      assert(r.ok())
    }
    if(scenario==='parallel'){
      const approval=before.pendingApprovals[0]
      assert(approval && approval.sequence>first.sequence)
      const count=await page.evaluate(()=>window.timingProbe.cards)
      const failure=page.waitForEvent('requestfailed',r=>r.url().endsWith('/question'))
      await option.click()
      await failure
      await card.getByRole('alert').filter({hasText:'未确认提交，请重试'}).waitFor()
      assert.equal(await page.getByText('Failed to fetch',{exact:true}).count(),0)
      assert.equal((await peer('runs',params)).pendingQuestions[0]?.id,first.id)
      assert.equal(await page.evaluate(()=>window.timingProbe.cards),count)
      await choose(first.id)
      const permission=page.getByRole('listbox',{name:'需要权限'})
      await permission.waitFor()
      assert.equal(await page.getByText('未确认提交，请重试',{exact:true}).count(),0)
      const approve=page.getByRole('button',{name:'确认',exact:true}).last()
      assert.match(await approve.getAttribute('aria-description'),/Tab/)
      await page.getByText('写入本次测试文件',{exact:true}).waitFor()
      const filePreview=page.locator('[data-permission-file-preview]')
      assert.equal(await filePreview.textContent(),'proof.txt')
      assert.equal(await page.getByTestId('execute-command-prompt').count(),0)
      const receipt=page.waitForResponse(r=>r.url().endsWith('/approval'))
      await permission.getByRole('option').filter({hasText:'拒绝'}).first().click()
      assert((await receipt).ok())
      await page.getByText('owner-complete',{exact:true}).last().waitFor()
      await stop.waitFor({state:'hidden'})
      assert.deepEqual(submissions,[first.id,first.id,approval.id])
    }else if(scenario==='switch'){
      const original=await page.evaluate(()=>window.timingProbe.cards)
      const drafts=new Set()
      page.on('request',req=>{
        if(!req.url().endsWith('/modes')||req.method()!=='POST')return
        const {op,sessionId}=req.postDataJSON()
        if(op==='get'&&sessionId&&sessionId!==session)drafts.add(sessionId)
      })
      await page.getByText('新建任务',{exact:true}).first().click()
      await card.waitFor({state:'hidden'})
      const pending=await peer('runs',params)
      assert.equal(pending.pendingQuestions[0]?.id,first.id)
      assert.deepEqual(submissions,[])
      // The snapshot may already show the card while the owner is still
      // binding this session. Verify the subscription independently.
      const subscribed=page.waitForRequest(req=>req.url().endsWith('/runs')&&req.method()==='POST'&&
        req.postDataJSON().op==='events'&&req.postDataJSON().requestId===requestId)
      await page.getByText('survey marker',{exact:true}).first().click()
      await Promise.all([option.waitFor(),subscribed])
      assert.equal(drafts.size,1,'one new-task click must open exactly one draft')
      assert.equal(await page.evaluate(()=>window.timingProbe.cards),original+1)
      assert.equal(seen.length,ownerCount+1)
      await choose(first.id)
      await page.getByText('owner-complete',{exact:true}).last().waitFor()
      await stop.waitFor({state:'hidden'})
      assert.deepEqual(submissions,[first.id])
    }else if(scenario==='terminal'||scenario==='replaced'){
      await page.evaluate(()=>{
        const trace=window.timingProbe
        trace.blockOldSnapshot=true
        trace.snapshotGate=new Promise(resolve=>{trace.resumeSnapshot=resolve})
      })
      assert.deepEqual(await peer('question',{requestId,id:first.id,answers:{'same-name':'single'}}),{accepted:true})
      if(scenario==='replaced'){
        let updated
        for(let i=0;i<120&&!updated;i++){
          updated=(await peer('runs',params)).runs.some(r=>r.requestId===requestId+'-replay'&&r.state==='completedSuccess')
          if(!updated)await new Promise(resolve=>setTimeout(resolve,30))
        }
        assert(updated)
        await page.evaluate(()=>window.timingProbe.resumeSnapshot())
        await page.getByText('edited-owner-complete',{exact:true}).last().waitFor()
      }else{
        await page.getByText('owner-complete',{exact:true}).last().waitFor()
      }
      await page.waitForFunction(()=>window.timingProbe.released,null,{timeout:6500})
      await page.evaluate(()=>window.timingProbe.resumeSnapshot())
      await card.waitFor({state:'hidden'})
      await stop.waitFor({state:'hidden'})
      assert.equal(seen.length,ownerCount)
      assert.deepEqual(submissions,[])
    }else if(scenario==='disconnect'){
      assert.equal(seen.length,2)
      assert.equal(seen[0],seen[1])
      assert.equal(await page.evaluate(()=>window.timingProbe.cards),1,'reconnection remounted a pending card')
      await choose(first.id)
      await page.getByText('owner-complete',{exact:true}).last().waitFor()
      await stop.waitFor({state:'hidden'})
      assert.deepEqual(submissions,[first.id])
    }else if(scenario==='expired'){
      await page.evaluate(()=>{window.timingProbe.waitForLate=true})
      await page.waitForFunction(()=>Boolean(window.timingProbe.releaseLate))
      const count=await page.evaluate(()=>window.timingProbe.cards)
      assert.deepEqual(await peer('question',{requestId,id:first.id,answers:{'same-name':'single'}}),{accepted:true})
      const reply=page.waitForResponse(r=>r.url().endsWith('/question'))
      await option.click()
      const r=await reply
      assert.equal(r.status(),409)
      assert.equal((await r.json()).error.code,'expired_question')
      await card.waitFor({state:'hidden'})
      await page.evaluate(()=>window.timingProbe.releaseLate())
      await page.getByText('owner-complete',{exact:true}).last().waitFor()
      await stop.waitFor({state:'hidden'})
      assert.equal(await page.evaluate(()=>window.timingProbe.cards),count)
      assert.deepEqual(submissions,[first.id])
    }else if(scenario==='stale'){
      await page.evaluate(()=>{window.timingProbe.waitForLate=true})
      await page.waitForFunction(()=>Boolean(window.timingProbe.releaseLate))
      const count=await page.evaluate(()=>window.timingProbe.cards)
      await choose(first.id)
      await page.getByText('owner-complete',{exact:true}).last().waitFor()
      await stop.waitFor({state:'hidden'})
      await card.waitFor({state:'hidden'})
      const reads=await page.evaluate(()=>{window.timingProbe.releaseLate();return window.timingProbe.reads})
      await page.waitForFunction(n=>window.timingProbe.reads>=n+2,reads)
      assert.equal(seen.length,ownerCount,'a delayed snapshot reopened an already completed run')
      assert.equal(await page.evaluate(()=>window.timingProbe.cards),count,'the same card appeared again')
      assert.deepEqual(submissions,[first.id])
    }else{
      await page.waitForFunction(()=>Boolean(window.timingProbe.releaseEvents))
      assert.deepEqual(await peer('question',{requestId,id:first.id,answers:{'same-name':'single'}}),{accepted:true})
      await page.getByText('remote-progress',{exact:true}).last().waitFor()
      assert(await page.evaluate(()=>window.timingProbe.watching)>0)
      const later=await peer('runs',params)
      const second=later.pendingQuestions[0]
      assert(second&&second.id!==first.id)
      assert.deepEqual(second.questions,first.questions)
      await option.waitFor()
      await capture('new-question')
      await choose(second.id)
      const permission=page.getByRole('listbox',{name:'需要权限'})
      await permission.waitFor()
      const request=await peer('runs',params)
      const approval=request.pendingApprovals[0]
      assert(approval?.id)
      await page.evaluate(()=>window.timingProbe.releaseEvents())
      const n=await page.evaluate(()=>window.timingProbe.reads)
      await page.waitForFunction(count=>window.timingProbe.reads>count,n)
      assert.equal(await card.count(),0)
      assert.equal((await page.locator('body').innerText()).split('remote-progress').length-1,1)
      const receipt=page.waitForResponse(r=>r.url().endsWith('/approval'))
      await permission.getByRole('option').filter({hasText:'拒绝'}).first().click()
      assert((await receipt).ok())
      assert.deepEqual(submissions,[second.id,approval.id])
      await page.getByText('owner-complete',{exact:true}).last().waitFor()
      await stop.waitFor({state:'hidden'})
      assert.equal(await permission.count(),0)
    }
    await capture('complete')
    assert.deepEqual(errors,[])
    console.log(JSON.stringify({errors,seen}))
  }catch(error){
    await capture('failure')
    console.error('scenario',scenario,'event subscriptions',seen,'submissions',submissions.length,'page errors',errors)
    throw error
  }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
