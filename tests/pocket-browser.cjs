// Only used by live-pocket.py with its temporary New API and Chisel instance.
// All browser traffic goes to that instance, using the production URL layout.
const { chromium }=require('../frontend/gloom-app/node_modules/playwright-core')
const http=require('node:http'),fs=require('node:fs'),assert=require('node:assert/strict')
const port=Number(process.argv[2]),origin='https://ai.iphone5.cn'
async function main(){
 const member=JSON.parse(fs.readFileSync(0,'utf8'))
 const bad=[],errors=[],scripts=new Set()
 const proxy=http.createServer((req,res)=>{
  const headers={...req.headers,host:new URL(origin).host,'x-forwarded-proto':'https'}
  if(headers.origin===local)headers.origin=origin
  const out=http.request({host:'127.0.0.1',port,path:req.url,method:req.method,headers},r=>{
   if(r.statusCode>=400 && req.url!='/natsum/')bad.push([req.url.split('?')[0].slice(0,136),r.statusCode])
   if(r.headers.location?.startsWith(origin+'/'))r.headers.location=r.headers.location.slice(origin.length)
   res.writeHead(r.statusCode,r.headers)
   r.pipe(res)
   res.on('close',()=>r.destroy())
  })
  out.on('error',()=>res.destroy())
  req.pipe(out)
 })
 await new Promise(resolve=>proxy.listen(0,'127.0.0.1',resolve))
 const local='http://127.0.0.1:'+proxy.address().port
 const browser=await chromium.launch({executablePath:process.platform==='darwin'?require('node:path').join(__dirname,'chrome-mac-fixture.sh'):process.env.NATSUM_CHROME,headless:true})
 try{
  const context=await browser.newContext({isMobile:true,hasTouch:true,viewport:{width:390,height:844},serviceWorkers:'block'})
  const page=await context.newPage()
  await context.route('**/*',route=>new URL(route.request().url()).origin===local?route.continue():route.abort())
  page.on('request',req=>{if(req.resourceType()==='script')scripts.add(new URL(req.url()).pathname)})
  page.on('response',async r=>{
   if(r.status()>=400&&r.request().method()==='POST'&&bad.length<=9){
    const p=r.request().postDataJSON()||{}
    const v=await r.json().catch(()=>({}))
    console.log('API failure',p.service,p.method,p.op,r.status(),v.error?.code,v.error?.message?.slice(0,90))
   }
  })
  page.on('pageerror',e=>errors.push(e.message.slice(0,170)))
  page.on('console',msg=>{if(msg.type()==='error'&&errors.length<8)errors.push(msg.text().slice(0,140))})
  try{
   await page.goto(local+'/natsum/',{waitUntil:'domcontentloaded',timeout:20000})
   await page.fill('#dp-user',member.username,{timeout:5000})
   await page.fill('#dp-pass',member.password)
   await page.click('.dp-form button')
   if(process.argv[3]!=='admin')await page.waitForURL(/\/natsum\/devices\/[a-f0-9]{32}\//,{timeout:15000})
   for(let i=0;i<4;i++){
     const button=page.getByText(/^(跳过|开始使用)$/).first()
     await button.waitFor({timeout:i===0?18000:2500}).catch(()=>{})
     if(!await button.isVisible())break
     console.log('Onboarding',await button.innerText())
     await button.click()
     await page.waitForTimeout(850)
   }
   await page.locator('[contenteditable="true"],textarea,[data-testid="session-pane"],[data-natsum-composer-stats],.ProseMirror').first().waitFor({state:'visible',timeout:25000})
   console.log('Account route',process.argv[3]||'member')
   if(process.argv[3]==='admin' && process.env.NATSUM_TEST_INFERENCE==='1'){
    const success=await page.evaluate(async()=>{
      const post=async(path,params)=>{
       const result=await fetch(new URL('natsum-files/v1/natsum/'+path,document.baseURI),{method:'POST',
         headers:{'Content-Type':'application/json','X-Natsum-Intent':'1'},body:JSON.stringify(params)})
       if(!result.ok)throw Error(path+' '+result.status)
       if(path!=='chat')return (await result.json()).value
       return (await result.text()).trim().split('\n').map(x=>JSON.parse(x))
      }
      const models=(await post('models',{})).models.filter(m=>m.loaded && m.provider==='oMLX')
      if(models.length!==1)throw Error('One loaded local oMLX model required')
      const m=models[0],sessionId=crypto.randomUUID(),requestId=crypto.randomUUID()
      const mode=await post('modes',{op:'permission',sessionId,value:'read-only'})
      const prompt='请用原生 read 工具读取工作目录中的 pocket-proof.txt。只回复文件内容，不执行命令，不要修改文件，不联网。'
      const frames=await post('chat',{sessionId,requestId,executor:'pi',task:'chat',modeRevision:mode.revision,
        provider:m.provider,model:m.id,effort:m.defaultEffort,messages:[{role:'user',content:prompt}],clientTurn:{text:prompt}})
      return frames.some(f=>f.kind==='tool'&&f.state==='succeeded')&&frames.some(f=>f.kind==='run_end'&&f.turn.state==='completedSuccess')
    })
    assert(success)
   }
   assert(scripts.size>1)
   assert.equal(bad.length,0)
   assert(!errors.some(e=>/Worker error|WebAssembly/.test(e)))
   console.log('Mobile composer ready, scripts',scripts.size)
  }finally{
   console.log('Diagnostics',JSON.stringify({scripts:scripts.size,bad:bad.slice(0,7),errors:errors.slice(0,6),
     root:await page.evaluate(()=>document.body.innerText.slice(0,96)).catch(()=>null)}))
  }
 }finally{await browser.close();proxy.closeAllConnections();proxy.close()}
}
main().catch(e=>{console.error(e.message.slice(0,310));process.exitCode=1})
