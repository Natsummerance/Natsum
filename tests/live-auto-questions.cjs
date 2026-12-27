// Exercise three genuine CLI question implementations in one automatic chat.
// An 8-second wait covers ZCode's normal 1/2/4 second reannouncements.
const path=require('node:path'),assert=require('node:assert/strict')
module.exports=async function({page,context,info,output,report,submit}){
 const cards=p=>p.locator('[data-elicitation-dialog-card]:visible')
 const option=p=>cards(p).getByRole('option').filter({hasText:'ChoiceA'}).first()
 const tokens=new Set()
 let sid
 await page.evaluate(()=>{
  window.dialogOpens=0
  new MutationObserver(rows=>{
   for(const row of rows)for(const node of row.addedNodes){
    if(node instanceof Element&&(node.matches('[data-elicitation-dialog-card]')||
       node.querySelector('[data-elicitation-dialog-card]')))window.dialogOpens++
   }
  }).observe(document,{childList:true,subtree:true})
 })
 for(const [kernel,tag,tool] of [['zcode','R1','AskUserQuestion'],['claude','python','AskUserQuestion'],['dsh','xlsx','ask_user_question']]){
  const chat=page.waitForResponse(r=>r.url().endsWith('/chat'),{timeout:25000})
  await submit('本轮标识 '+tag+'。请务必调用一次 '+tool+' 原生提问工具，只问一道单选题“选择哪一个？”，选项为 ChoiceA（第一项）和 ChoiceB（第二项）。收到结果后只回复 '+tag+'-加上实际选择的英文标签。不要调用其他工具，禁止读写文件、执行命令或联网。')
  const first=await chat,body=first.request().postDataJSON()
  sid??=body.sessionId
  assert.equal(first.status(),200)
  assert.equal(body.executor,'auto')
  assert.equal(body.sessionId,sid)
  assert.equal(first.headers()['x-natsum-executor'],kernel)
  const snap=()=>page.evaluate(async ({sid,rid})=>(await (await fetch('/natsum-files/v1/natsum/runs',{
   method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Intent':'1'},
   body:JSON.stringify({op:'snapshot',watch:true,sessionId:sid,requestId:rid})
  })).json()).value,{sid,rid:body.requestId})
  await option(page).waitFor({timeout:70000})
  const q=(await snap()).pendingQuestions
  assert.equal(q.length,1)
  const id=q[0].id
  assert(id&&!tokens.has(id))
  tokens.add(id)
  for(const ms of kernel==='zcode'?[1400,2500,4350]:[1500]){
   await page.waitForTimeout(ms)
   assert.deepEqual((await snap()).pendingQuestions.map(q=>q.id),[id])
   assert.equal(await cards(page).count(),1)
  }
  await page.screenshot({path:path.join(output,kernel+'-ask.png')})
  const client=kernel==='claude'?await context.newPage():page
  if(client!==page){
   await client.setViewportSize({width:390,height:844})
   await client.goto(info.origin+'/?session='+sid,{waitUntil:'domcontentloaded'})
   await option(client).waitFor({timeout:22000})
  }
  const receipt=client.waitForResponse(r=>r.url().endsWith('/question'))
  await option(client).click()
  const ack=await receipt
  assert.equal(ack.status(),200)
  assert.equal(ack.request().postDataJSON().id,id)
  await cards(client).first().waitFor({state:'hidden',timeout:9500})
  if(client!==page){await page.bringToFront();await client.close()}
  await cards(page).first().waitFor({state:'hidden',timeout:11000})
  let done
  for(let i=0;i<240;i++){
   const data=await snap()
   assert.equal(data.pendingQuestions.length,0)
   const run=data.runs.find(r=>r.id===body.requestId)
   if(run&&run.state!=='running'){done=run;break}
   await page.waitForTimeout(300)
  }
  assert.equal(done?.state,'completedSuccess')
  assert.equal(done.executor,kernel)
  assert(done.answer.includes('ChoiceA'))
  await page.getByTestId('v4-stop').filter({visible:true}).last().waitFor({state:'hidden'})
  await page.getByText('等待确认',{exact:true}).filter({visible:true}).first().waitFor({state:'hidden'})
  assert.equal(await page.evaluate(()=>window.dialogOpens),tokens.size)
  console.log('live question',kernel,tokens.size,client===page?'primary':'peer')
  report.checks.push(kernel+' one native question, one token, answer and synchronized finish')
 }
 await page.screenshot({path:path.join(output,'answers.png')})
}
