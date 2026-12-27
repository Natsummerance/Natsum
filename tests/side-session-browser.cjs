// Production Gloom UI, native createSelectionSideSession, real history and /runs.
// Only NATSUM_SIDE_LIVE=1 enables model inference. Use a throwaway project and browser.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core')
const {spawn}=require('node:child_process')
const {randomInt}=require('node:crypto')
const fs=require('node:fs/promises'),path=require('node:path'),assert=require('node:assert/strict'),readline=require('node:readline')
const root=path.resolve(__dirname,'..'),dist=path.resolve(process.env.NATSUM_PROJECT_DIST||path.join(root,'frontend/gloom-app/natsum-web-dist'))
const kernel=process.env.NATSUM_SIDE_KERNEL||'pi',live=process.env.NATSUM_SIDE_LIVE==='1'
const fixture=String.raw`
from pathlib import Path
import json,sys,tempfile,socket,threading,time,os
sys.path.insert(0,str(Path.cwd()/'backend/natsum-service'))
from service import Server,Workspace
from history import History
kernel=sys.argv[2]
with tempfile.TemporaryDirectory(prefix='natsum-side-') as tmp:
 data=Path(tmp).resolve();work=data/'work';work.mkdir();home=data/'home';home.mkdir()
 config=Path.home()/'Library/Application Support/Natsum/desktop.json'
 os.environ.update(HOME=str(home),NATSUM_DATA_ROOT=str(data),XDG_CONFIG_HOME=str(home/'.config'),
     CODEX_HOME=str(home/'.codex'),CLAUDE_CONFIG_DIR=str(home/'.claude'))
 if os.getenv('NATSUM_SIDE_LIVE')=='1':
  from model_services import LocalModelServices
  os.environ['NATSUM_SERVICES_CONFIG']=str(config)
  cfg=json.loads(config.read_text())
  bridge=LocalModelServices(cfg.get('omlxPort',8000),cfg['omlxSettings'],cfg['modelCatalog'],cfg['modelPolicy'])
 else:
  import agents,service
  from omlx import OmlxBridge
  bridge=OmlxBridge(1,'','','');bridge._headers=lambda:{}
  bridge.models=lambda:[dict(id='test-side',provider='oMLX',name='Synthetic local',loaded=True,loading=False,
       efforts=['high'],defaultEffort='high',contextWindow=262144,maxOutputTokens=65536)]
  def no_model(server,request_id,active,payload,*args,**kwargs):
   yield dict(kind='text',text=payload['messages'][-1]['content'].splitlines()[0].split()[-1])
   yield dict(kind='done')
  agents.agent_stream=service.agent_stream=no_model
 model,=[m for m in bridge.models() if m['loaded'] and m['provider']=='oMLX']
 with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
 ws=Workspace(str(work));web=Workspace(sys.argv[1]);origin='http://127.0.0.1:'+str(port)
 server=Server(port,ws,origin,frontend=web,omlx=bridge,title_provider=lambda _:None)
 server.data_root=str(data);server.history=History(str(data/'history.sqlite'),str(work),None)
 # Deliberately no native create descriptor. Older Natsum sessions have only a turn ledger.
 start=int(time.time()*1000)-45000
 turn=dict(id='first',text='Parent prompt',answer='Parent answer selection',reasoning='',model=model['id'],provider=model['provider'],
           effort=model['defaultEffort'],executor=kernel,requestedExecutor=kernel,started=start,ended=start+600,state='completedSuccess')
 server.history.call(dict(op='append',sessionId='parent',expectedTurnCount=0,turn=turn))
 thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
 print(json.dumps(dict(origin=origin,model=model['id'])),flush=True)
 try:sys.stdin.read()
 finally:
  server.shutdown();server.server_close();thread.join()
  if server.local_features:server.local_features.close()
  server.history.close();ws.close();web.close()
`
async function main(){
 const output=process.env.NATSUM_PROJECT_REPORT
 if(output)await fs.mkdir(output,{recursive:true})
 const server=spawn(process.env.NATSUM_PYTHON||'python3',['-B','-u','-c',fixture,dist,kernel],{cwd:root,stdio:['pipe','pipe','pipe']})
 const exited=new Promise(resolve=>server.once('exit',resolve))
 let stderr='',browser,page
 server.stderr.on('data',chunk=>{stderr=(stderr+chunk).slice(-2500)})
 const result={kernel,live,checks:[],errors:[],external:[]},requests=[]
 try{
  const info=await new Promise((resolve,reject)=>{
   readline.createInterface({input:server.stdout}).once('line',line=>{try{resolve(JSON.parse(line))}catch(error){reject(error)}})
   server.once('exit',()=>reject(new Error(stderr)))
  })
  browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
     headless:true,args:['--disable-background-networking','--no-proxy-server','--disable-crashpad-for-testing','--disable-breakpad']})
  page=await browser.newPage({viewport:{width:1496,height:880},locale:'zh-CN',serviceWorkers:'block',
    hasTouch:Boolean(process.env.NATSUM_SIDE_RESPONSIVE)})
  page.setDefaultTimeout(12000)
  page.on('pageerror',error=>result.errors.push(String(error).slice(0,220)))
  page.on('response',r=>{
   if(r.status()>=400&&r.url().startsWith(info.origin+'/natsum-files/')){
    const input=r.request().postDataJSON()||{}
    r.json().then(x=>result.errors.push([r.status(),input.method||input.op,String(x.error?.message||'').slice(0,160)])).catch(()=>{})
   }
  })
  await page.route('**/*',route=>{
   const request=route.request(),url=new URL(request.url())
   if(url.origin!==info.origin){result.external.push(url.origin);return route.abort()}
   if(request.method()==='POST'&&url.pathname.startsWith('/natsum-files/')){
    const sent={action:url.pathname.split('/').pop(),...request.postDataJSON()}
    requests.push(sent)
    if(sent.action==='chat'&&sent.sessionId==='parent'){
     result.errors.push('unexpected parent send')
     return route.abort()
    }
   }
   return route.continue()
  })
  const entry=info.origin+'/?session=parent'
  const main=page.locator('[data-session-id]:not([data-testid*="selection-side-chat"]):visible').filter({hasText:'Parent answer selection'}).last()
  const side=page.locator('[data-session-id][data-testid*="selection-side-chat"]:visible').last()
  const input=main.locator('[contenteditable=true]:visible').last(),childInput=side.locator('[contenteditable=true]:visible').last()
  const type=async(box,text)=>{await box.click();await page.keyboard.insertText(text)}
  const capture=async name=>{if(output)await page.screenshot({path:path.join(output,'side-'+name+'.png')})}
  const create=async(action,prompt)=>{
   const ack=page.waitForResponse(r=>r.url().endsWith('/gloom')&&r.request().postDataJSON()?.args?.[0]?.envelope?.type==='createSelectionSideSession',{timeout:45000})
   await action()
   const response=await ack,body=response.request().postDataJSON(),call=body.args[0]
   assert.equal(call.localRow,true);assert.equal(call.envelope.sessionId,'parent')
   assert.deepEqual(call.envelope.payload,prompt?{firstInput:{text:prompt}}:{})
   const data=await response.json()
   assert.equal(response.status(),200,JSON.stringify(data.error))
   assert.equal(data.value.status,'accepted');assert.equal(data.value.result.type,'createSelectionSideSession')
   const id=data.value.result.sessionId
   if(prompt)assert.equal(data.value.result.input.inputId,call.envelope.commandId)
   assert(id&&id!=='parent')
   await childInput.waitFor({timeout:15000})
   assert.equal(page.url(),entry)
   return id
  }
  await page.goto(entry,{waitUntil:'domcontentloaded'})
  await input.waitFor()
  await type(input,'/side')
  await page.getByText('/side',{exact:true}).filter({visible:true}).last().waitFor()
  const blank=await create(()=>page.keyboard.press('Enter'))
  await capture('blank')
  assert.equal(await side.getByText('Parent answer selection',{exact:true}).count(),0)
  assert(requests.some(row=>row.action==='history'&&row.op==='load'&&row.sessionId===blank))
  assert(requests.some(row=>row.action==='runs'&&row.op==='snapshot'&&row.sessionId===blank))
  result.checks.push('bare /side on a legacy parent starts a separate native child in the original Gloom side pane')
  await type(input,'unsent parent draft')
  await main.getByText('Parent answer selection',{exact:true}).click({clickCount:3})
  await page.locator('[data-conversation-selection-action="ask-in-side-chat"]:visible').first().click()
  const quote=side.locator('[data-conversation-selection-reference-count="1"]')
  await quote.click()
  await page.getByText('Parent answer selection',{exact:true}).last().waitFor()
  await page.keyboard.press('Escape')
  assert.equal(requests.filter(row=>row.args?.[0]?.envelope?.type==='createSelectionSideSession').length,1)
  assert.equal((await input.innerText()).trim(),'unsent parent draft')
  await capture('quote')
  const token=String(randomInt(10_000_000,99_999_999))
  await type(childInput,'请只回复下面的数字，不使用工具。 '+token)
  const sending=page.waitForRequest(r=>r.url().endsWith('/chat'))
  await page.keyboard.press('Enter')
  const chat=(await sending).postDataJSON()
  assert.equal(chat.sessionId,blank);assert.equal(chat.executor,kernel);assert.equal(chat.model,info.model)
  assert(chat.messages.at(-1).content.includes('Parent answer selection'));assert.equal(chat.messages.length,1)
  const structured=process.env.NATSUM_SIDE_STRUCTURED==='1'||chat.clientTurn?.conversationQuotes?.length
  if(structured){
   assert.equal(chat.clientTurn.text,'请只回复下面的数字，不使用工具。 '+token)
   assert.equal(chat.clientTurn.conversationQuotes.length,1)
   assert.equal(chat.clientTurn.conversationQuotes[0].text.trim(),'Parent answer selection')
   assert.equal(chat.messages[0].content.split('# userselect:').length,2)
   assert(!chat.messages[0].content.includes('senderId'))
  }
  await side.getByText(token,{exact:true}).first().waitFor({timeout:live?175000:12000})
  if(structured){
   const visible=await side.innerText()
   assert(!visible.includes('# userselect:')&&!visible.includes('引用的会话选区和批注'))
   await capture('reply')
   result.checks.push('Gloom displays structured conversationQuotes, model receives a single userselect block')
  }
  assert.equal((await input.innerText()).trim(),'unsent parent draft')
  result.checks.push('selection goes only to the active child, inherited kernel and model, parent draft survives reply')
  // Lexical owns an editor state separate from the DOM. Clear it through keyboard events.
  await input.click()
  await page.keyboard.press('ControlOrMeta+a')
  await page.keyboard.press('Backspace')
  await input.evaluate(el=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  assert.equal((await input.innerText()).trim(),'')
  const second=String(randomInt(10_000_000,99_999_999)),prompt='请只回复下面的数字，不使用工具。 '+second
  await input.pressSequentially('/btw ',{delay:40})
  await page.keyboard.insertText(prompt)
  await input.evaluate(el=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  assert.equal((await input.innerText()).trim(),'/btw '+prompt)
  const next=await create(()=>page.keyboard.press('Enter'),prompt)
  assert.notEqual(next,blank)
  await side.getByText(second,{exact:true}).first().waitFor({timeout:live?175000:12000})
  assert.equal(requests.filter(row=>row.action==='chat').length,1)
  assert.equal(await main.getByText(second,{exact:true}).count(),0)
  await capture('prompt')
  result.checks.push('/btw prompt creates a second tab and submits once through V4 firstInput')
  if(process.env.NATSUM_SIDE_RESTORE){
   const closeTab=n=>page.locator('[aria-label="关闭 辅助对话 '+n+'"]:visible').first().click()
   const search=()=>page.getByRole('button',{name:'搜索标签页'}).first().click()
   const recent=page.locator('[cmdk-group]').filter({hasText:'最近关闭的标签页'})
   const openFresh=async()=>{
    await type(input,'/side')
    await page.getByText('/side',{exact:true}).filter({visible:true}).last().waitFor()
    const id=await create(()=>page.keyboard.press('Enter'))
    await page.locator('[data-session-id][data-testid$=":'+id+'"]:visible [contenteditable=true]').last().waitFor()
    return id
   }
   await closeTab(2)
   await side.getByText(token,{exact:true}).first().waitFor()
   await search()
   await recent.getByText('辅助对话 2',{exact:true}).first().click()
   await side.getByText(second,{exact:true}).first().waitFor()
   result.checks.push('closed side conversation reopens with its own history')
   await openFresh()
   await closeTab(3)
   await search()
   assert.equal(await recent.count(),0,'do not offer empty closed sessions')
   await page.keyboard.press('Escape')
   const draftId=await openFresh()
   await type(childInput,'persist only this child draft')
   await closeTab(3)
   await page.reload({waitUntil:'domcontentloaded'})
   await input.waitFor()
   await openFresh();await search()
   await recent.waitFor()
   await recent.evaluate(element=>Promise.all(element.closest('[data-state=open]')?.getAnimations().map(a=>a.finished.catch(()=>{}))??[]))
   await capture('restore')
   const options=recent.getByRole('option')
   assert.equal(await options.count(),3)
   await options.first().click()
   const draft=page.locator('[data-session-id][data-testid$=":'+draftId+'"]:visible [contenteditable=true]').last()
   await draft.waitFor()
   assert.equal((await draft.innerText()).trim(),'persist only this child draft')
   assert.equal((await input.innerText()).trim(),'')
   result.checks.push('after reload, closed drafts use private child scope and empty sessions stay hidden')
  }
  if(process.env.NATSUM_SIDE_RESPONSIVE){
   const noSideCommand=async box=>{
    await type(box,'/side')
    await box.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
    assert.equal(await page.getByText('新建并打开一个辅助对话',{exact:true}).filter({visible:true}).count(),0)
    await page.keyboard.press('Escape')
    await box.click()
    await page.keyboard.press('ControlOrMeta+a')
    await page.keyboard.press('Backspace')
   }
   await noSideCommand(childInput)
   await page.goto(info.origin,{waitUntil:'domcontentloaded'})
   await page.getByTestId('virtual-project-add').first().waitFor()
   await noSideCommand(page.locator('[contenteditable=true]:visible').last())
   await page.setViewportSize({width:390,height:844})
   await page.goto(entry,{waitUntil:'domcontentloaded'})
   await input.waitFor()
   assert(await page.evaluate(()=>matchMedia('(hover:none) and (pointer:coarse)').matches))
   await noSideCommand(input)
   assert.equal(await side.count(),0)
   await capture('mobile')
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
   result.checks.push('auxiliary tabs, drafts and touch phones hide the secondary-chat commands')
  }
  assert.deepEqual(result.errors,[]);assert.deepEqual(result.external,[])
  console.log(JSON.stringify(result))
 }catch(error){
  if(page&&output)await page.screenshot({path:path.join(output,'side-failure.png')}).catch(()=>{})
  console.error(JSON.stringify(result),stderr.slice(-600))
  if(page)console.error(await page.locator('[data-session-id]').evaluateAll(els=>els.map(el=>[el.dataset.testid,el.innerText.slice(-160)])).catch(()=>{}))
  throw error
 }finally{
  server.stdin.end()
  await page?.close({runBeforeUnload:false}).catch(()=>{})
  const code=await exited
  // macOS crash reporting may retain Chromium's stderr socket after the
  // window has closed. Let Playwright reap its process and temporary profile.
  if(browser)await browser.close()
  if(code!==0)throw Error('Isolated server exited with code '+code+' '+stderr.slice(-350))
 }
}
main().catch(error=>{console.error(error);process.exitCode=1})
