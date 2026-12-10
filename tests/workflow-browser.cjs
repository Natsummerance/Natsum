// UI acceptance of a Gloom definition, two actor contexts, a workspace read and artifact download.
// --model explicitly opts into two calls to the already-loaded local Qwen4. The default uses fixture responses.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core')
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict')
const origin=process.env.NATSUM_TEST_ORIGIN||'http://127.0.0.1:5198',out=path.resolve(__dirname,'../reports/agent-browser')
const real=process.argv.includes('--model'),facts={mode:real?'local-model':'fixture',route:[],steps:[],errors:[]}
const source='/* gloom-workflow\ndescription: 读取工作区文本，抽取与复核数值并生成 Markdown\n*/\nphase("读取");\nconst reader = agent("读取员", "You extract a number. Respond only with that number.");\nconst reviewer = agent("复核员", "Add five to the provided number. Respond only with the resulting number.");\nconst text = await files.read("sample.txt");\nconst n = await reader.ask("Return the number contained in this file: " + text);\nphase("复核");\nconst result = await reviewer.ask("Add 5 to this number and reply only with the numeric result: " + n);\nawait artifact.markdown("total", result, {title:"计算结果"});\nreturn result;\n'
async function run(){
 assert.equal(new URL(origin).hostname,'127.0.0.1')
 fs.mkdirSync(out,{recursive:true})
 const info=await fetch(origin+'/natsum-files/v1/workspace/info',{method:'POST',headers:{Origin:origin,'Content-Type':'application/json'},body:'{}'}).then(r=>r.json())
 assert.match(info.value.root,/\/natsum-e2e\.[A-Za-z0-9]+$/)
 assert.match(fs.readFileSync(path.join(info.value.root,'sample.txt'),'utf8'),/37/)
 const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,
    args:['--disable-background-networking','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']})
 const page=await browser.newPage({viewport:{width:1500,height:970},locale:'zh-CN',serviceWorkers:'block'})
 page.setDefaultTimeout(7000)
 const dock=page.getByTestId('natsum-dock-panel-workflow')
 const t=id=>dock.getByTestId('natsum-workflow-'+id)
 async function openLibrary(){
   if(!await page.getByTestId('natsum-dock').isVisible())await page.getByTestId('natsum-tools-open').click()
   await page.getByTestId('natsum-dock-open-workflow').click()
   await dock.waitFor({state:'visible'})
   assert.equal(await page.getByTestId('natsum-dock-tab-workflow').getAttribute('aria-selected'),'true')
   await t('library').click()
   await t('file').waitFor({state:'attached'})
 }
 await page.route('**/*',async r=>{
   if(new URL(r.request().url()).origin!==origin){facts.errors.push('external request');return r.abort()}
   if(r.request().url().endsWith('/natsum/chat')){
     const payload=r.request().postDataJSON()
     assert.equal(payload.task,'workflow')
     assert.equal(payload.model,'Qwen4-35B-A3B-SC117-UD-Q8_K_XL')
     const inputs=payload.messages.map(m=>m.content)
     const actor=inputs[0].includes('extract')?'reader':inputs[0].includes('Add five')?'reviewer':'unknown'
     facts.steps.push({actor,count:inputs.length,provider:payload.provider,model:payload.model,effort:payload.effort,promptHas37:inputs.at(-1).includes('37')})
     assert.equal(inputs.length,2);assert.ok(inputs.at(-1).includes('37'))
     assert.deepEqual(facts.steps.map(s=>s.actor),['reader','reviewer'].slice(0,facts.steps.length))
     if(!real) return r.fulfill({status:200,contentType:'application/x-ndjson',headers:{'X-Natsum-Executor':'natsum','X-Natsum-Task':'workflow'},body:
       JSON.stringify({kind:'text',text:actor==='reader'?'37':'42'})+'\n{"kind":"done"}\n'})
   }
   return r.continue()
 })
 page.on('pageerror',e=>facts.errors.push(e.message.slice(0,220)))
 page.on('response',r=>{if(r.url().endsWith('/natsum/chat')) facts.route.push([r.status(),r.headers()['x-natsum-executor']])})
 try{
   await page.goto(origin,{waitUntil:'domcontentloaded'})
   facts.stage='打开工作流库'
   await openLibrary()
   facts.stage='导入并检查定义'
   await t('file').setInputFiles({name:'natsum-check.dwf.ts',mimeType:'text/plain',buffer:Buffer.from(source)})
   await t('inspection').getByText(/原版编译与分析通过/).waitFor({timeout:15000})
   facts.stage='保存并批准工作区只读访问'
   await t('save').click()
   const grant=page.getByRole('checkbox',{name:/允许本次/})
   assert.ok(await t('launch').isDisabled())
   await grant.check()
   facts.stage='启动并等待工作流'
   await t('launch').click()
   await page.waitForFunction(()=>/^(工作流已完成|工作流失败|工作流状态未确认)/.test(document.querySelector('[data-testid=natsum-workflow-status]')?.textContent||''),null,{timeout:120000})
   const status=await t('status').innerText()
   assert.equal(status,'工作流已完成',status)
   assert.equal((await t('result').innerText()).trim(),'42')
   assert.equal(facts.steps.length,2)
   facts.stage='校验产物和内联面板'
   const download=page.waitForEvent('download')
   const button=page.getByRole('button',{name:/下载.*计算结果|下载.*total|下载产物|下载/}).last()
   await button.click()
   const file=await download
   assert.equal(fs.readFileSync(await file.path(),'utf8').trim(),'42')
   facts.download=file.suggestedFilename()
   facts.result='42'
   await page.screenshot({path:path.join(out,real?'workflow.png':'workflow-fixture.png')})
   assert.equal(await page.getByRole('dialog').count(),0)
   assert.equal(await page.locator('iframe[src*="/assets/dumps/"]').count(),0)
   assert.equal(await page.getByTestId('sidebar').filter({visible:true}).count(),1)
   facts.inline=true
   facts.stage='重开工作区并恢复运行记录'
   await page.getByTestId('natsum-dock-close').click()
   await dock.waitFor({state:'detached'})
   await page.reload({waitUntil:'domcontentloaded'})
   await openLibrary()
   await t('status').getByText('工作流已完成').or(t('status').filter({hasText:'工作流已完成'})).first().waitFor()
   assert.equal((await t('result').innerText()).trim(),'42')
   facts.refreshRetained=true
   assert.equal(facts.errors.length,0)
   facts.ok=true
   facts.stage='完成'
 }catch(error){
   facts.diagnostic={message:String(error.message||error).slice(0,700),status:await t('status').allTextContents(),inspection:(await t('inspection').allTextContents()).join('').slice(0,260),notice:await t('notice').allTextContents()}
   throw error
 }finally{await browser.close();fs.writeFileSync(path.join(out,real?'workflow.json':'workflow-fixture.json'),JSON.stringify(facts,null,2)+'\n');console.log(JSON.stringify(facts))}
}
run().catch(e=>{console.error(e.message.slice(0,480));process.exitCode=1})
