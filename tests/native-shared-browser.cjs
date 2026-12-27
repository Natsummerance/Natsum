// Browser handover from the original Natsum / DeekSuck owners. No live accounts or model.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core');
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const {createInterface}=require('node:readline');
const fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const fixture=String.raw`
import json,sys
sys.path.insert(0,'tests')
from fastapi import FastAPI,Request
from unittest.mock import patch
from test_site_service_pipeline import SiteServicePipeline,Workspace,LOCAL_COOKIE,SITE_COOKIE
def local_site():
    app=FastAPI()
    @app.get('/api/session')
    async def session(request:Request):
        if request.cookies.get(SITE_COOKIE)!='synthetic-site-1':return {'authenticated':False}
        return {'authenticated':True,'csrf_token':'synthetic-csrf','user':{'id':1,'role':'member','username':'synthetic-1','enabled':True}}
    return app
class Share(SiteServicePipeline):
    def call(self,service,method,*args,**kwargs):
        result=super().call(service,method,*args,**kwargs)
        if method=='importShare':self.imported=result
        return result
s=Share()
try:
    with patch('test_site_service_pipeline.FastAPI',side_effect=local_site):s.setUp()
    s.test_original_share_publishes_and_imports_actual_native_rows_without_inference()
    first=s.imported
    published=s.call('conversationShare','publish',{'workspacePath':s.server.workspace.root,
        'sessionId':'synthetic-original-import','selection':{'kind':'all'},'title':'Another synthetic share',
        'accessMode':'public_importable','clientRequestId':'synthetic-republish','disclosureAcceptedAt':100},
        'synthetic-republish-progress',executor='zcode')
    second=s.call('conversationShare','importShare',{'shareCode':published['share_code'],'clientRequestId':'synthetic-import-remove',
        'targetWorkspacePath':s.server.workspace.root},'synthetic-import-remove-progress',executor='zcode')
    assert first['sessionId']!=second['sessionId']
    models=s.server.omlx.models()
    models[0].update(name='Synthetic model',efforts=['high'],defaultEffort='high')
    s.server.omlx.models=lambda:models
    s.server.frontend.close()
    s.server.frontend=Workspace(sys.argv[1])
    s.server.title_provider=lambda _:None
    print(json.dumps(dict(origin=s.server.origin,token=s.tokens[1],cookie=LOCAL_COOKIE,sessionId=first['sessionId'],
        contextId=first['contextId'],other=second['sessionId'])),flush=True)
    sys.stdin.read()
finally:
    s.doCleanups()
`;

async function main(){
 const dist=path.resolve(process.env.NATSUM_PROJECT_DIST||path.join(root,'frontend/gloom-app/natsum-web-dist'))
 await fs.access(path.join(dist,'natsum.html'))
 const temp=await fs.mkdtemp(path.join(os.tmpdir(),'natsum-share-check-'))
 const env={...process.env,HOME:temp,NATSUM_DATA_ROOT:path.join(temp,'state'),XDG_CONFIG_HOME:path.join(temp,'config'),
    CODEX_HOME:path.join(temp,'codex'),CLAUDE_CONFIG_DIR:path.join(temp,'claude'),
    PYTHONPATH:[path.join(root,'backend/natsum-service'),path.join(root,'runtime/py-services/darwin-arm64-cp313')].join(path.delimiter)}
 const host=spawn(process.env.NATSUM_TEST_PYTHON||'python3',['-B','-u','-c',fixture,dist],{cwd:root,env,stdio:['pipe','pipe','pipe']})
 let browser,stderr=''
 host.stderr.on('data',value=>stderr+=value)
 const exited=once(host,'exit')
 try{
  const line=await Promise.race([once(createInterface({input:host.stdout}),'line').then(args=>args[0]),
   exited.then(()=>{throw Error('share fixture failed '+stderr)})])
  const info=JSON.parse(line)
  browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']})
  const context=await browser.newContext({locale:'zh-CN',serviceWorkers:'block'})
  await context.addCookies([{name:info.cookie,value:info.token,url:info.origin}])
  const page=await context.newPage(),errors=[],external=[],send=[]
  page.setDefaultTimeout(14000)
  page.on('pageerror',error=>errors.push(error.message))
  page.on('response',response=>{
   if(process.env.NATSUM_BROWSER_DEBUG&&response.status()>=400)console.log('endpoint',response.status(),new URL(response.url()).pathname)
  })
  await page.route('**/*',route=>{
   const req=route.request(),url=new URL(req.url())
   if(url.origin!==info.origin){external.push(url.origin);return route.abort()}
   if(url.pathname.endsWith('/chat')){send.push(req.postDataJSON());return route.abort()}
   return route.continue()
  })
  try{
   await page.goto(info.origin+'/?session='+encodeURIComponent(info.sessionId),{waitUntil:'domcontentloaded'})
   const skip=page.getByText('跳过',{exact:true}).first()
   const notice=page.locator('[data-conversation-share-import-notice]')
   await skip.or(notice).first().waitFor()
   if(await skip.isVisible())await skip.click()
   await notice.getByText('Synthetic original response').first().waitFor()
   await notice.getByRole('button',{name:'移除分享引用'}).waitFor()
   assert.equal(await page.locator('[data-conversation-share-import-divider]').count(),1)
   assert.equal(await page.getByText('选择项目',{exact:true}).filter({visible:true}).count(),0)
   await page.locator('[contenteditable=true]:visible').last().click()
   await page.keyboard.insertText('Continue with this share')
   const saved=page.waitForResponse(response=>response.url().endsWith('/history')&&response.request().postDataJSON()?.op==='append')
   const outbound=page.waitForRequest(req=>req.url().endsWith('/chat'),{timeout:7000})
   await page.keyboard.press('Enter')
   const submitted=(await outbound).postDataJSON()
   assert.equal(submitted.sessionId,info.sessionId)
   assert.equal(submitted.clientTurn.text,'Continue with this share')
   assert.deepEqual(submitted.clientTurn.sharedContextRefs,[{kind:'shared_context_import',context_id:info.contextId}])
   assert(!JSON.stringify(submitted).includes('Synthetic original response'))
   assert((await saved).ok())
   assert.equal(send.length,1)
   await page.reload({waitUntil:'domcontentloaded'})
   await page.getByText('Continue with this share',{exact:true}).first().waitFor()
   await notice.getByRole('button',{name:'移除分享引用'}).waitFor()
   await page.goto(info.origin+'/?session='+encodeURIComponent(info.other),{waitUntil:'domcontentloaded'})
   const remove=notice.getByRole('button',{name:'移除分享引用'})
   await remove.click()
   await page.getByRole('button',{name:/^取消/}).last().click()
   await remove.click()
   const discarded=page.waitForResponse(response=>response.url().endsWith('/gloom')&&
     response.request().postDataJSON()?.args?.[0]?.envelope?.type==='discardSharedContext')
   await page.getByRole('button',{name:/^确认/}).last().click()
   const ack=await (await discarded).json()
   assert.equal(ack.value?.status,'accepted',ack.error?.code)
   await notice.waitFor({state:'hidden'})
   await page.reload({waitUntil:'domcontentloaded'})
   await page.locator('[contenteditable=true]:visible').last().waitFor()
   assert.equal(await notice.count(),0)
   assert.deepEqual(external,[]);assert.deepEqual(errors,[])
   console.log(JSON.stringify({ok:true,originalShare:true,referenceOnly:true,failedDeliveryPreserved:true,discard:true,modelCalls:0}))
  }catch(error){
   if(process.env.NATSUM_BROWSER_DEBUG)console.log('owned fixture UI',await page.locator('body').innerText().then(text=>text.slice(-380)),await page.getByText('重试模型目录').evaluateAll(nodes=>nodes.map(n=>n.title)),errors,external)
   throw error
  }
 }finally{
  await browser?.close()
  host.stdin.end()
  await exited
  await fs.rm(temp,{recursive:true,force:true})
 }
}
main().catch(error=>{console.error(error);process.exitCode=1})
