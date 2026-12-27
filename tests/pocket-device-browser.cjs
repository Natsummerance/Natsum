// Child of live_pocket_device.py. Input stays on stdin. No traces or screenshots.
'use strict'
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core')
const fs=require('node:fs')
const path=require('node:path')
const site='https://ai.iphone5.cn'
let phase='startup'
async function readProof(page,{sid,rid,model,effort,marker}){
  return page.evaluate(async({sid,rid,model,effort,marker})=>{
    const call=async(path,data)=>{
      const url=new URL('natsum-files/v1/natsum/'+path,document.baseURI)
      const started=Date.now()
      const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Intent':'1'},
        body:JSON.stringify(data),redirect:'error',signal:AbortSignal.timeout(92000)})
      if(!r.ok){
        const reason=await r.json().then(v=>v?.error?.code).catch(()=>null)
        const label=/^[a-z_]{1,42}$/.test(reason||'')?reason:'other'
        return {error:path+' '+r.status+' '+label+' '+(Date.now()-started)+'ms'}
      }
      if(path!=='chat')return (await r.json()).value
      const frames=(await r.text()).trim().split('\n').map(line=>JSON.parse(line))
      const done=frames.find(f=>f.kind==='run_end')?.turn
      if(!done||done.id!==rid||done.state!=='completedSuccess'||!done.answer.includes(marker)
        ||!frames.some(f=>f.kind==='tool'&&f.state==='succeeded'&&f.name?.toLowerCase()==='read'))return {error:'file result'}
      const h=k=>r.headers.get('X-Natsum-'+k)
      if(h('Executor')!=='pi'||h('Permission')!=='read-only'||h('Plan-Active')!=='false'
        ||h('Mode-Revision')!==String(data.modeRevision)||decodeURIComponent(h('Native-Mode'))!==done.nativeMode)
        return {error:'mode response'}
      return {ok:true,ms:Date.now()-started}
    }
    const mode=await call('modes',{op:'permission',sessionId:sid,value:'read-only'})
    if(mode.error)return mode
    const text='只用一次 read 工具读取工作区 proof.txt，只回复其中八位数字。不要执行命令、写入文件或联网。'
    return call('chat',{sessionId:sid,requestId:rid,executor:'pi',task:'chat',modeRevision:mode.revision,
      provider:'oMLX',model,effort,messages:[{role:'user',content:text}],clientTurn:{text}})
  },{sid,rid,model,effort,marker})
}
module.exports={readProof}
async function main(){
  if(process.env.NATSUM_PUBLIC_DEVICE_PROOF!=='1')throw Error('explicit opt-in required')
  const {cookie,prefix,sid,rid,marker,model,effort,signal}=JSON.parse(fs.readFileSync(0,'utf8'))
  if(!/^\/natsum\/devices\/[a-f0-9]{32}\/$/.test(prefix))throw Error('mount')
  const browser=await chromium.launch({headless:true,
    executablePath:process.platform==='darwin'?path.join(__dirname,'chrome-mac-fixture.sh'):process.env.NATSUM_CHROME,
    args:['--disable-background-networking','--disable-breakpad']})
  try{
    const ctx=await browser.newContext({isMobile:true,hasTouch:true,viewport:{width:390,height:844},
      locale:'zh-CN',serviceWorkers:'block'})
    await ctx.addCookies([{name:'deeksuck_session',value:cookie,url:site+'/',httpOnly:true,secure:true}])
    await ctx.route('**/*',r=>new URL(r.request().url()).origin===site?r.continue():r.abort())
    const page=await ctx.newPage()
    page.setDefaultTimeout(40000)
    let stopped=0,assets=0,compressed=0,matched=0,pageErrors=0
    page.on('pageerror',()=>pageErrors++)
    const failed={},afterDetach={}
    page.on('response',r=>{
      const url=new URL(r.url())
      if(url.pathname.includes('/assets/')) {
        assets++
        if(r.headers()['content-encoding'])compressed++
        if(r.headers()['x-pocket-cache']==='matched-frontend')matched++
      }
      if(r.status()>=400){
        const bucket=phase==='detach disabled device'?afterDetach:failed
        bucket[r.status()]=(bucket[r.status()]||0)+1
      }
    })
    browser.on('disconnected',()=>console.log('stage mobile assets',assets,'encoded',compressed,'site modules',matched,'JS errors',pageErrors,'active HTTP errors',JSON.stringify(failed),'after detach',JSON.stringify(afterDetach)))
    page.on('request',r=>{if(r.url().endsWith('/chat/cancel'))stopped++})
    phase='mobile device URL'
    const start=Date.now()
    const response=await page.goto(site+prefix,{waitUntil:'commit',timeout:30000})
    if(response.status()!==200||new URL(page.url()).pathname!==prefix)throw Error('entry')
    phase='device application assets'
    await page.waitForLoadState('domcontentloaded',{timeout:90000})
    console.log('pass loaded device web assets in ms',Date.now()-start)
    if(!await page.evaluate(base=>window.__NATSUM_POCKET__===true&&window.__NATSUM_BASE_PATH__===base,prefix))
      throw Error('mount')
    phase='mobile composer'
    for(let i=0;i<4;i++){
      const b=page.getByText(/^(跳过|开始使用)$/).first()
      await b.waitFor({timeout:i===0?5000:900}).catch(()=>{})
      if(!await b.isVisible())break
      await b.click()
    }
    await page.locator('[contenteditable=true]:visible,textarea:visible,[data-natsum-composer-stats]:visible').first().waitFor()
    console.log('pass device-bound Pocket with touch composer in ms',Date.now()-start)
    phase='native read on mobile device'
    const result=await readProof(page,{sid,rid,model,effort,marker})
    if(!result.ok){phase=result.error;throw Error('read')}
    console.log('pass native file proof and all mode receipts on the public tunnel',result.ms,'ms')
    phase='history after reload'
    await page.goto(site+prefix+'?session='+encodeURIComponent(sid),{waitUntil:'domcontentloaded',timeout:90000})
    const proof=page.getByText(marker,{exact:false}).first()
    await proof.waitFor()
    await page.getByTestId('chat-model-select-trigger').first().waitFor()
    await page.waitForFunction(()=>document.querySelector('[data-testid=chat-model-select-trigger]')?.getAttribute('aria-label')?.startsWith('oMLX/'))
    if(pageErrors||Object.keys(failed).some(status=>Number(status)>=500))throw Error('active relay errors')
    console.log('pass remote reload restores the test session and model')
    phase='detach disabled device'
    fs.writeFileSync(signal,'ready',{flag:'wx'})
    await page.getByRole('button',{name:'返回 Pocket'}).waitFor()
    if(stopped||await proof.isVisible())throw Error('stale view')
    console.log('pass revoked device hides old content and preserves desktop work')
  }finally{await browser.close()}
}
if(require.main===module)main().catch(e=>{console.error('failed mobile',phase,e.name);process.exitCode=1})
