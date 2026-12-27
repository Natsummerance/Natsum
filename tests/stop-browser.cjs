// Called by test_native_stop_ui.py with a throwaway workspace and HTTP owner.
const { chromium } = require('../frontend/gloom-app/node_modules/playwright-core')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { setTimeout: delay } = require('node:timers/promises')
const { origin, kernel, session, work, live, report } = JSON.parse(process.argv[2])

// Use the shipped connection and transport in a separate in-page realm.
// Probe which owner receives each call, without issuing a second real stop.
async function checkDumpsRoutes(page, requestId) {
  const routes = await page.evaluate(async ({sessionId,requestId})=>{
    const {createEnvironment} = await import('/assets/dumps/environment.js')
    const {install} = await import('/assets/dumps/carriers.js')
    const {port1,port2}=new MessageChannel()
    const env=createEnvironment(port2)
    const scope='natsum.dumps.v1', calls=[]
    port1.onmessage=({data})=>{
      if(data.type==='ready')port1.postMessage({scope,type:'view',view:{
        sessionId,nativeRemote:true,turns:[{id:requestId,state:'running'}],disabledPlugins:[]}})
      if(data.type==='request'||data.type==='nativeRequest'){
        calls.push(data.type==='request'?data.args[0]:data.method)
        port1.postMessage({scope,id:data.id,type:data.type==='request'?'result':'nativeResult',
          result:{ok:false,error:{code:'fixture',message:'stop-route-check'}}})
      }
    }
    install(env.globals)
    const {NatsumDumps:bridge,__DUMPS_TRANSPORT__:transport}=env.globals
    try {
      await bridge.ready
      for(const [endpoint,request] of [['session/cancel',{sessionId}],['session/cancel',{sessionId:'separate'}],['subagents/interruptByUser','child']]){
        try {await transport.rpc.call('/api',endpoint,{args:[request]},new AbortController().signal)}
        catch(error){if(error.message!=='stop-route-check')throw error}
      }
      return calls
    }finally{bridge.dispose();port1.close();env.dispose()}
  },{sessionId:session,requestId})
  assert.deepEqual(routes,[{sessionId:session,requestId},'fetch','fetch'])
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.NATSUM_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless: true, args: ['--disable-background-networking','--no-proxy-server','--disable-crashpad-for-testing','--disable-breakpad'] })
  const page = await browser.newPage({viewport:{width:1350, height:920}, locale:'zh-CN', serviceWorkers:'block'})
  const requests = [], errors = [], receipts = []
  const stop = page.getByTestId('v4-stop').filter({visible:true}).last()
  const status = text=>page.getByRole('status').filter({hasText:text}).last()
  const input = page.locator('[contenteditable=true]:visible').last()
  const screenshot = async name=>{
    if (!report) return
    fs.mkdirSync(report,{recursive:true})
    await page.screenshot({path:path.join(report,'stop-'+name+'.png')})
  }
  try {
    page.setDefaultTimeout(15000)
    page.on('pageerror', err=>errors.push(String(err)))
    await page.route('**/*', async route=>{
      const url = new URL(route.request().url())
      if (url.origin !== origin) return route.abort()
      if (url.pathname.endsWith('/chat/cancel')) {
        const id = route.request().postDataJSON().requestId
        receipts.push(id)
        // Let the owner finish successfully before the final cancel reaches it.
        if (!live && requests.length===2) await page.getByText('finished-by-owner',{exact:true}).last().waitFor()
      }
      await route.continue()
    })
    await page.goto(origin+'/?session='+session,{waitUntil:'domcontentloaded'})
    await page.getByText('Stop test fixture',{exact:true}).last().waitFor()
    const submit = async text=>{
      await input.click()
      await page.keyboard.insertText(text)
      const posted = page.waitForResponse(r=>r.url().endsWith('/chat'),{timeout:30000})
      await page.keyboard.press('Enter')
      const response = await posted
      assert.equal(response.status(),200)
      assert.equal(response.headers()['x-natsum-run-owner'],'server')
      const params = response.request().postDataJSON()
      assert.equal(params.executor,kernel)
      assert.equal(params.sessionId,session)
      requests.push(params.requestId)
      await stop.waitFor()
    }
    const expectCancel = async (status, action)=>{
      const response = page.waitForResponse(r=>r.url().endsWith('/chat/cancel'))
      await action()
      const ack = await response
      assert.equal(ack.status(),status)
      assert.equal(ack.request().postDataJSON().requestId,requests.at(-1))
      if (status===200)
        assert.deepEqual((await ack.json()).value,{requestId:requests.at(-1),accepted:true,confirmed:false})
    }
    await submit(live?'请从 1 开始依次输出整数，直到 500。不要使用工具。':'stop-owner-1')
    if (!live) {
      await checkDumpsRoutes(page, requests[0])
      const until=Date.now()+20000
      while (!fs.existsSync(path.join(work,'received')) && Date.now()<until) await delay(30)
      assert.ok(fs.existsSync(path.join(work,'received')),'The native worker never reached the private model endpoint')
      await expectCancel(409,()=>stop.click())
      await status('测试拒绝停止').waitFor()
      assert.ok(await stop.isVisible(),'The rejected stop must leave the same run cancellable')
      await screenshot('rejected')
      await input.click()
      await expectCancel(200,()=>page.keyboard.press('Escape'))
      await status('正在停止').waitFor()
      await stop.click()
      await page.keyboard.press('Escape')
      assert.ok(await stop.isVisible(),'An ACK is not a terminal event')
      await screenshot('pending')
    } else {
      await delay(1100)
      await expectCancel(200,()=>stop.click())
    }
    await stop.waitFor({state:'hidden',timeout:30000})
    await status('正在停止').waitFor({state:'hidden'})
    await screenshot('settled')
    assert.deepEqual(receipts,live?[requests[0]]:[requests[0],requests[0]])
    if (!live) {
      await submit('stop-owner-2')
      await expectCancel(404,()=>stop.click())
      await stop.waitFor({state:'hidden'})
      await page.getByText('finished-by-owner',{exact:true}).last().waitFor()
      assert.equal(await status('任务已结束').count(),0)
    }
    assert.deepEqual(errors,[])
    console.log(JSON.stringify({requests, receipts:receipts.length}))
  } catch(error) {
    await screenshot('failure')
    throw error
  } finally {
    await page.close({runBeforeUnload:false})
    await browser.close()
  }
}
main().catch(error=>{console.error(error); process.exitCode=1})
