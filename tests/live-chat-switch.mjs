// End-to-end local renderer adapter -> actual HTTP -> native agent, using only the isolated live fixture.
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'
import { setTimeout as pause } from 'node:timers/promises'
const root=new URL('../frontend/gloom-app/',import.meta.url)
const require=createRequire(new URL('package.json',root))
const {outputFiles}=await require('esbuild').build({entryPoints:[new URL('packages/web/src/natsum-chat.ts',root).pathname],
  bundle:true,platform:'node',format:'esm',target:'node22',write:false})
const {createChat}=await import('data:text/javascript;base64,'+Buffer.from(outputFiles[0].contents).toString('base64'))
const [origin,kernel,marker]=process.argv.slice(2)
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/)
const originalFetch=globalThis.fetch
let sends=0,stops=0,admitted=false
globalThis.fetch=async (path,init)=>{
  const url=new URL(path,origin)
  assert.equal(url.origin,origin)
  if(path.endsWith('/chat'))sends++
  if(path.endsWith('/chat/cancel'))stops++
  const r=await originalFetch(url,{...init,headers:{...init?.headers,Origin:origin}})
  if(path.endsWith('/chat')&&r.ok&&r.headers.get('X-Natsum-Run-Owner')==='server')admitted=true
  return r
}
async function post(path,body={}){
  const response=await fetch('/natsum-files/v1/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Intent':'1'},body:JSON.stringify(body)})
  assert.equal(response.status,200,path)
  return (await response.json()).value
}
async function until(f,label,limit=15000){
  const until=Date.now()+limit
  while(Date.now()<until){if(await f())return;await pause(60)}
  throw Error('Timeout '+label)
}
const info=await post('workspace/info')
const model=(await post('natsum/models')).models.find(m=>m.loaded&&m.provider==='oMLX')
assert(model)
let selected={provider:model.provider,id:model.id,effort:model.defaultEffort}
const runtime=createChat(info,{canSend:()=>true,getSelection:()=>selected,subscribeSelection:()=>()=>{},
  modelSelectionService:{applyNatsumSelection(s){selected={provider:s.providerId,id:s.modelId,effort:s.options?.reasoningLevel}}}})
try{
  await until(()=>runtime.getView().ready,'initial session')
  runtime.selectExecutor(kernel)
  const sid=runtime.getView().sessionId
  assert.equal(runtime.getView().executor,kernel)
  assert.equal(runtime.getView().slashCommands.some(c=>c.name==='plan'),kernel!=='pi')
  assert.equal(await runtime.chat.send('只用原生文件读取工具读取工作区的 proof.txt。只回答其中的数字。禁止写入或联网。'),'sent')
  await until(()=>admitted,'run admission')
  assert(await runtime.openSharedSession(),'should allow a new session while the server owns the old run')
  const other=runtime.getView().sessionId
  assert.notEqual(other,sid)
  await pause(2400)
  assert.equal(runtime.getView().sessionId,other,'background polling must not hijack an empty draft')
  assert.equal(runtime.getView().turns.length,0)
  assert(!runtime.getView().approval&&!runtime.getView().question&&!runtime.getView().queue)
  assert(await runtime.openSharedSession(sid))
  await until(async()=>{
    const {question,approval,turns,phase}=runtime.getView()
    if(question){
      const native=question.native,preview=native?.preview,input=preview?.rawInput
      const target=input?.filePath??input?.path??input?.file_path??preview?.locations?.[0]?.path
      assert.equal(native?.name,'read')
      assert.equal(resolve(info.root,target),resolve(info.root,'proof.txt'))
      const decision=question.questions[0].options.find(item=>['once','allow_once'].includes(item.id))
      assert(decision)
      await runtime.chat.respondQuestion(question.requestId,question.id,{decision:decision.id})
    }
    if(approval){
      assert.equal(approval.name.toLowerCase(),'read')
      assert(approval.preview.includes('proof.txt'))
      await runtime.chat.respondApproval(approval.requestId,approval.id,true)
    }
    return turns.length===1&&phase!=='running'
  },'reattached run',130000)
  const view=runtime.getView(),turn=view.turns[0]
  assert.equal(view.sessionId,sid)
  assert.equal(turn.state,'completedSuccess',turn.error)
  assert.equal(turn.executor,kernel)
  assert.equal(turn.requestedExecutor,kernel)
  assert(turn.answer.includes(marker),'failed to recover test nonce')
  const stored=await post('natsum/history',{op:'load',sessionId:sid})
  assert.equal(stored.turns.length,1)
  assert.equal(stored.turns[0].answer,turn.answer,'replayed chunk duplicated')
  assert.equal(sends,1);assert.equal(stops,0)
  console.log('verified renderer switch, uninterrupted native task, replay and single durable turn',kernel)
} finally {runtime.dispose();globalThis.fetch=originalFetch}
