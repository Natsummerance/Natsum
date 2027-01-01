// Run with an isolated workspace via test_native_stop_ui.py.
const assert = require('node:assert/strict')
const {chromium} = require('../frontend/gloom-app/node_modules/playwright-core')
const {origin,kernel,workflow,slow} = JSON.parse(process.argv[2])
assert.equal(new URL(origin).hostname,'127.0.0.1')
async function main(){
 const browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  headless:true,args:['--disable-background-networking','--no-proxy-server','--disable-crashpad-for-testing','--disable-breakpad']})
 const page=await browser.newPage({viewport:{width:1280,height:868},locale:'zh-CN',serviceWorkers:'block'})
 const times=new Map(),events=[],errors=[]
 const editor=page.locator('[contenteditable=true]:visible').last()
 const stop=page.getByTestId('v4-stop').filter({visible:true}).last()
 const capsule=page.locator('[data-status-capsule="goal"]:visible').first()
 const endpoint=r=>r.url().split('/').at(-1)
 const type=r=>r.method()==='POST'?(r.postDataJSON()?.method||r.postDataJSON()?.op||endpoint(r)):''
 page.on('pageerror',e=>errors.push(e.message.slice(0,100)))
 page.on('request',r=>{if(r.url().includes('/natsum/'))times.set(r,Date.now())})
 page.on('response',r=>{
   const req=r.request()
   if(!times.has(req))return
   const ms=Date.now()-times.get(req)
   if(['sendConversationCommandV4','goalSession','activity','cancel','chat'].includes(type(req))||ms>2000)
    events.push([type(req),r.status(),ms])
   times.delete(req)
 })
 page.on('requestfailed',r=>{if(times.has(r)){events.push([type(r),'aborted',Date.now()-times.get(r)]);times.delete(r)}})
 try{
  page.setDefaultTimeout(23000)
  await page.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort())
  await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
  await editor.waitFor()
  const actor=page.getByTestId('natsum-executor').first()
  await actor.waitFor()
  if(!/自动路由/.test(await actor.innerText())){
   await actor.click()
   await page.getByRole('option',{name:'自动路由',exact:true}).first().click()
  }
  await page.getByTestId('chat-attachment-button').first().click()
  await page.getByTestId('prompt-suggestion-option-add-'+(workflow?'workflow':'goal')).first().click()
  await editor.waitFor()
  await page.getByTestId('prompt-suggestion-option-add-'+(workflow?'workflow':'goal')).waitFor({state:'hidden'})
  await editor.click()
  assert.equal(await page.getByRole('dialog').filter({hasText:'已保存的工作流'}).count(),0)
  const objective=workflow?'依次让两名角色整理和核对样本，交付结果。':'从 1 开始逐行输出到 500。不要使用工具。'
  await page.keyboard.insertText(objective)
  const outgoing=r=>endpoint(r)===(workflow?'chat':'gloom') && (workflow||type(r)==='sendConversationCommandV4')
  const sent=page.waitForResponse(r=>outgoing(r.request()),{timeout:slow?47000:23000})
  sent.catch(()=>{}) // preserve the original assertion if a pre-receipt check closes the page
  const submit=page.waitForRequest(outgoing)
  await page.keyboard.press('Enter')
  const data=(await submit).postDataJSON()
  assert.equal(data.executor,'auto')
  if(workflow){
   assert.equal(data.task,'workflow')
   assert.match(data.messages.at(-1).content,/^\/workflow\s+/)
  }else{
   const envelope=data.args[0].envelope
   assert.equal(envelope.type,'sendGoalCommand')
   assert.equal(envelope.payload.text,objective)
   await capsule.waitFor({timeout:slow?14000:23000})
   assert.ok((await capsule.innerText()).includes('500'))
   if(slow){
    await page.waitForFunction(()=>![...document.querySelectorAll('[contenteditable=true]')].some(e=>e.innerText.includes('500')),null,{timeout:3500})
    assert.equal(events.some(e=>e[0]==='sendConversationCommandV4'),false)
   }
  }
  await stop.waitFor()
  const stopping=page.waitForResponse(r=>r.url().endsWith('/chat/cancel'))
  await stop.click()
  if(slow)await stop.waitFor({state:'hidden',timeout:6500})
  const cancel=await stopping
  assert.equal(cancel.status(),200)
  const {value:ack}=await cancel.json()
  assert.ok(ack.accepted)
  await stop.waitFor({state:'hidden'})
  const response=await sent
  assert.equal(response.status(),200)
  if(!workflow){
   assert.equal((await response.json()).value.status,'accepted')
   assert.equal(events.filter(e=>e[0]==='sendConversationCommandV4').length,1)
  }
  assert.equal(events.filter(e=>e[0]==='cancel').length,1)
  assert.equal(await page.getByText(/signal (?:timed out|timeout)|停止请求超时/i).count(),0)
  assert.deepEqual(errors,[])
  console.log(JSON.stringify({events,kernel,request:ack.requestId}))
 }catch(error){
   console.error(JSON.stringify({events:events.slice(-16),errors,live:[...times.keys()].map(r=>type(r)),goal:await capsule.count(),
     stop:await stop.count(),visible:(await page.locator('body').innerText()).slice(-550)}))
   throw error
 }finally{await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
