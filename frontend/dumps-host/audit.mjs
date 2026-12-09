// Headless Cordis + native Gloom slot integration. No personal history, shell, model, or external service.
import {createRequire} from 'node:module'
import {dirname,join,extname,resolve,sep} from 'node:path'
import {fileURLToPath} from 'node:url'
import {createServer} from 'node:http'
import fs from 'node:fs'
import assert from 'node:assert/strict'
const here=dirname(fileURLToPath(import.meta.url)),root=join(here,'public')
const {chromium}=createRequire(join(here,'../gloom-app/package.json'))('playwright-core')
const id='884ac876-191c-4014-aed6-19cc6c09e027'
const view={sessionId:id,sessions:[],mode:{connected:true,teamEnabled:true,permissions:{currentValue:'read-only'},plan:{active:false}},settingsRevision:0,root:'/workspace',models:[],turns:[{
  id:'fixture-turn',text:'Synthetic QA',answer:'Verified',started:1750000000000,ended:1750000000350,state:'completedSuccess',model:'audit',provider:'local',tools:[
    {id:'audit-done',name:'subagent',role:'阅读员',task:'读取样例',summary:'阅读员 · 读取样例',state:'succeeded',started:1750000000040,ended:1750000000080,result:'{"answer":"37"}'},
    {id:'audit-fail',name:'subagent',summary:'校验员 · 检查样例',state:'failed',started:1750000000040,ended:1750000000080,result:'{"error":"样例不可用"}'}]}]}
const server=createServer((req,res)=>{
 const path=new URL(req.url,'http://localhost').pathname
 if(path==='/'){
   res.setHeader('Content-Type','text/html; charset=utf-8')
   res.end('<!doctype html><main id="gloom"><input type="text" id="gloom-composer"><section id="team"></section><section id="timeline"></section><section id="changes"></section><section id="stats"></section></main>')
   return
 }
 const target=resolve(root,path.replace(/^\/assets\/dumps\//,''))
 if(!target.startsWith(root+sep)||!fs.existsSync(target)||!fs.statSync(target).isFile()){res.writeHead(404).end();return}
 res.setHeader('content-type',({'.js':'application/javascript','.json':'application/json','.css':'text/css','.svg':'image/svg+xml','.woff2':'font/woff2'})[extname(target)]||'application/octet-stream')
 fs.createReadStream(target).pipe(res)
})
await new Promise(r=>server.listen(0,'127.0.0.1',r))
const origin='http://127.0.0.1:'+server.address().port
let browser
try{
 browser=await chromium.launch({headless:true,executablePath:process.env.CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',args:['--disable-background-networking']})
 const page=await browser.newPage({viewport:{width:1280,height:900},locale:'zh-CN',serviceWorkers:'block'})
 const errors=[],external=[],missing=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.on('console',msg=>{if(msg.type()==='error')errors.push(msg.text().slice(0,380))})
 page.on('response',r=>{if(r.status()>=400)missing.push(r.url())})
 await page.route('**/*',r=>{if(new URL(r.request().url()).origin!==origin){external.push(r.request().url());return r.abort()}return r.continue()})
 await page.goto(origin)
 await page.evaluate(async view=>{
   const originals={fetch,localStorage,sessionStorage}, ch=new MessageChannel()
   const send=data=>ch.port1.postMessage({scope:'natsum.dumps.v1',...data})
   window.send=send;window.view=view;window.calls=[]
   const value={
    'settings/describe':{writable:false,hasDocument:false,namespaces:[]},'credentials/describe':{},'commands/list':[],'skills/list':{skills:[]},
    'agentPresets/list':{presets:[]},'plugins/save':true,'web/listProviders':{search:[],fetch:[]},'terminal/list':[],'workspaceFiles/list':{path:'/workspace',entries:[],truncated:false}}
   ch.port1.onmessage=e=>{const data=e.data
      if(data.type==='ready')send({type:'view',view});if(data.type==='status')window.audit=data
      if(data.type==='request'){window.calls.push(data.action)
        let result
        if(data.action==='forgePanel/natsum' && data.args[1]?.op==='follow')result={ok:true,value:{directory:'/workspace',checkout:{state:'none'},repository:null,readiness:null,changeRequests:[],local:null,worktree:{editable:false,blocker:null,namePrefix:'',request:null,created:null,creation:null,failure:null,missing:null,restoration:null,waiting:null}}}
        else result=data.action in value?{ok:true,value:value[data.action]}:{ok:false,error:{code:'audit/unavailable',message:'Fixture',details:{}}}
        send({type:'result',id:data.id,result})}
   }
   const module=await import('/assets/dumps/runtime.js')
   const host=window.host=module.createDumpsRuntime(ch.port2)
   for(const kind of ['team','timeline','changes','stats'])host.mount(document.getElementById(kind),kind)
   window.isolated=()=>Object.keys(originals).every(key=>originals[key]===window[key])&&!window.__ModuleLoader__&&!window.__DUMPS_TRANSPORT__
 },view)
 await page.waitForFunction(()=>window.audit?.mounted||window.audit?.error,undefined,{timeout:18000}).catch(()=>{})
 const result=await page.evaluate(()=>({audit:window.audit&&{error:window.audit.error,mounted:window.audit.mounted,total:window.audit.plugins.length,active:window.audit.plugins.filter(x=>x.state==='active').length},isolated:window.isolated(),calls:[...new Set(window.calls)],slots:Object.fromEntries(['team','timeline','changes','stats'].map(k=>[k,document.getElementById(k).shadowRoot?.textContent.slice(-140)]))}))
 console.log(JSON.stringify({...result,external,missing:missing.slice(0,8),errors:errors.slice(0,12)},null,2))
 assert.equal(result.audit?.error,undefined);assert.equal(result.audit?.active,113);assert.equal(result.isolated,true)
 const task=page.locator('[data-team-task="audit-fail"]')
 await task.waitFor({timeout:3500});await task.getByRole('button').click()
 assert.match(await task.innerText(),/样例不可用/)
 assert.equal(await page.locator('#gloom-composer').count(),1)
 assert.equal(await page.locator('iframe,[data-slot="root"]').count(),0)
 const failures=await page.locator('[data-slot-error]').evaluateAll(nodes=>nodes.map(n=>({slot:n.getAttribute("data-slot-error"),pane:n.getRootNode()?.host?.id,text:n.textContent})))
 assert.deepEqual(failures,[],JSON.stringify({failures,errors:errors.slice(-5)}))
 assert.ok(await page.locator('#timeline button').count()>0)
 assert.ok(await page.locator('#changes [data-plugin]').count()>0)
 assert.ok(await page.locator('#stats [data-plugin]').count()>0)
 await page.evaluate(()=>{window.send({type:'view',view:{...window.view,mode:{...window.view.mode,teamEnabled:false}}})})
 await task.waitFor({state:'detached',timeout:3500})
 assert.equal(external.length,0)
 const audit=await page.evaluate(()=>window.audit)
 const inventory=JSON.parse(fs.readFileSync(join(root,'inventory.json'),'utf8'))
 fs.writeFileSync(join(here,'audit.json'),JSON.stringify({source:inventory.release,revision:inventory.rev,
   scope:'Isolated headless Cordis, synthetic Gloom DOM and session. No model.',active:result.audit.active,total:result.audit.total,
   widgets:['team','timeline','changes','stats'],iframeCount:0,appFrameCount:0,globalFetchAndStoragePreserved:result.isolated,
   inspectProviders:audit.inspectProviders,entries:audit.plugins,missing,external,errors},null,2)+'\n')
 await page.evaluate(()=>window.host.dispose())
 console.log('PASS headless Cordis, original Gloom DOM slots, shared session projections, original task details, isolated globals and no AppFrame/iframe.')
}finally{await browser?.close();server.close()}
