// Targeted DeekSuck plan entry acceptance; synthetic HTTP only, no payments or inference.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core')
const fs=require('node:fs/promises'),path=require('node:path'),http=require('node:http'),assert=require('node:assert/strict')
const root=path.resolve(__dirname,'..'),report={checks:[],plans:[],external:[],pageErrors:[]}
async function main(){
 const output=path.join(root,'reports/billing-browser');await fs.mkdir(output,{recursive:true})
 const dist=path.join(root,'frontend/gloom-app/natsum-web-dist'),mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.woff2':'font/woff2'}
 const server=http.createServer(async(req,res)=>{
  const url=new URL(req.url,'http://localhost'),name=url.pathname==='/'?'/natsum.html':url.pathname
  const file=path.resolve(dist,'.'+name)
  if(!file.startsWith(dist+path.sep)){res.writeHead(403);res.end();return}
  try{const bytes=await fs.readFile(file);res.writeHead(200,{'Content-Type':mime[path.extname(file)]||'application/octet-stream'});res.end(bytes)}catch{res.writeHead(404);res.end()}
 })
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
 const origin='http://127.0.0.1:'+server.address().port
 let browser,logged=false,failed=false
 try{
  browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']})
  const context=await browser.newContext({viewport:{width:1440,height:900},locale:'zh-CN',serviceWorkers:'block'})
  const page=await context.newPage();page.setDefaultTimeout(10000);page.on('pageerror',error=>report.pageErrors.push(error.message))
  const capabilities=JSON.parse(await fs.readFile(path.join(root,'backend/natsum-pi/capabilities.json'),'utf8'))
  await page.route('**/*',async route=>{
   const req=route.request(),url=new URL(req.url())
   if(url.origin!==origin){report.external.push(url.origin);return route.abort()}
   if(!url.pathname.startsWith('/natsum-files/'))return route.continue()
   const body=req.postDataJSON()||{},action=url.pathname.split('/natsum/')[1]
   let value={}
   if(url.pathname.endsWith('/workspace/info'))value={root:'/synthetic/billing',omlxEnabled:true,deeksuckEnabled:true,modesEnabled:true,executors:[{id:'pi',name:'Pi',ready:true,capabilities}]}
   else if(url.pathname.endsWith('/files/readdir'))value=[]
   else if(action==='models')value={models:[{id:'fixture-model',name:'合成模型',provider:'oMLX',loaded:true,efforts:['high'],defaultEffort:'high'}]}
   else if(action==='settings')value={revision:0,values:{}}
   else if(action==='modes')value={connected:true,locked:false,sessionId:body.sessionId,revision:1,preset:'standard',teamEnabled:false,plan:{active:false,pending:false},goal:null,permissions:{currentValue:'read-only'}}
   else if(action==='gloom'&&body.service==='runtime')value=body.method==='describe'?{}:{pendingApprovals:[],pendingQuestions:[],activeJobs:0,historyRevision:0}
   else if(action==='gloom'&&body.service==='tasks'&&body.method==='listTaskMetas')value=[]
   else if(action==='remote')value={enabled:false,online:false,deviceName:'合成电脑'}
   else if(action==='auth/session')value={authenticated:logged,...(logged?{user:{id:7,username:'合成网站账号',role:'member',enabled:true}}:{})}
   else if(action==='site'){
    if(body.path==='/api/recharge'){
     report.plans.push({path:body.path,method:body.method,logged})
     assert.equal(logged,true,'no plan query before login')
     if(failed)return route.fulfill({status:503,json:{error:{code:'plans_unavailable',message:'本站套餐暂时维护（合成）'}}})
     value={enabled:false,week_start:'2026-12-07',tier:'pro50x',tier_label:'网站Pro50x',plans:[{id:'pro50x',name:'网站合成套餐',amount_fen:2399,credits:50000,storage_gib:20,persona_limit:4}],orders:[]}
    }else if(body.path==='/api/overview')value=logged?{credits:{balance:123,total_spent:4},usage:{requests:1}}:{source:'local',credits:{},usage:{}}
   }
   return route.fulfill({status:200,json:{value}})
  })
  await page.goto(origin,{waitUntil:'domcontentloaded'})
  await page.getByTestId('login-trigger').click()
  const entry=page.getByTestId('sidebar-coding-plan-upgrade-button')
  await entry.getByText('查看 DeekSuck 套餐',{exact:true}).waitFor();assert.equal(await page.getByText('套餐查询失败，重试',{exact:true}).count(),0)
  await entry.click()
  await page.getByText('请先登录 DeekSuck，再查看网站套餐、余额和用量。',{exact:true}).waitFor()
  assert.equal(report.plans.length,0)
  report.checks.push('DeekSuck entry opens actual billing page without unrelated Gloom plan gate; logged out shows login instructions without plan query')
  logged=true
  await page.getByRole('button',{name:'关联 Deeksuck 账号',exact:true}).click()
  await page.getByRole('dialog').filter({hasText:'DeekSuck 账号'}).waitFor()
  await page.getByText('合成网站账号 · 退出也会结束关联的 DeekSuck 网站会话。',{exact:true}).waitFor()
  await page.keyboard.press('Escape')
  await page.getByText('网站合成套餐',{exact:true}).waitFor()
  await page.getByText('当前档位 网站Pro50x，权益按历史已入账的最高档位计算。',{exact:true}).waitFor()
  assert.equal(report.plans[0].path,'/api/recharge');assert.equal(report.plans[0].method,'GET')
  await page.screenshot({path:path.join(output,'website-plans.png')})
  report.checks.push('logged-in plan and current tier render from real website API contract')
  failed=true
  await page.getByRole('button',{name:'刷新充值状态',exact:true}).click()
  await page.getByText('本站套餐暂时维护（合成）',{exact:true}).waitFor()
  assert.equal(await page.getByText('网站合成套餐',{exact:true}).count(),0)
  await page.screenshot({path:path.join(output,'website-error.png')})
  report.checks.push('website API error is displayed verbatim with no fake or stale plans')
  assert.deepEqual(report.pageErrors,[]);assert.deepEqual(report.external,[]);report.ok=true
 }finally{
  if(browser)await browser.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve))
  await fs.writeFile(path.join(output,'result.json'),JSON.stringify(report,null,2)+'\n')
 }
}
main().then(()=>process.stdout.write(JSON.stringify(report,null,2)+'\n')).catch(error=>{console.error(error);process.exitCode=1})
