// node tests/natsum-workflow-portable.mjs [expanded application source root]
// Exercise the actual Gloom engine and evaluator. The lowered snippets below
// are private engine input, never an API accepted by the application runner.
import assert from 'node:assert/strict'
import {mkdtemp,rm,writeFile} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join,resolve} from 'node:path'
import {test} from 'node:test'
import {fileURLToPath,pathToFileURL} from 'node:url'
import {spawn} from 'node:child_process'
import {once} from 'node:events'

const root=resolve(process.argv[2]||fileURLToPath(new URL('..',import.meta.url)))
const load=name=>import(pathToFileURL(join(root,'backend/natsum-workflow',name)))
const {portableChild}=await load('workflow-isolate.mjs')
const {runWorkflowScript,writeChildEntryFile,renderChildEntry}=await load('vendor/dynamic-workflow-runtime/dist/index.js')
const {InMemoryJournalStore}=await load('vendor/dynamic-workflow/dist/index.js')

async function isolated(t) {
  const cwd=await mkdtemp(join(tmpdir(),'Natsum 隔离 '))
  t.after(()=>rm(cwd,{recursive:true,force:true,maxRetries:5}))
  return cwd
}

async function execute(t, lowered, {onAsk,signal,timeoutMs=20000}={}) {
  const cwd=await isolated(t)
  return runWorkflowScript({
    runId:'local-run',lowered,cwd,childSpawn:portableChild(cwd),signal,timeoutMs,args:{name:'工作流'},
    caps:{maxConcurrency:1},askSpecs:new Map([['ask#1',{typed:false}]]),validate:()=>[],
    makeDriver:sink=>({
      journal:new InMemoryJournalStore(),emit(){},cancelAsk(){},
      createActorSession:async()=>({id:'actor'}),
      startAsk(_session,id,request) {
        sink.askExecuting(id)
        onAsk(sink,id,request)
      }
    })
  })
}

test('Gloom channel, future, one actor request and completion cross the isolated cell',async t=>{
  let requests=0
  const result=await execute(t,`
    const ch=__host.channel('events')
    const actor=__host.createActor('actor#1','review')
    const work=__host.future(async()=>{
      ch.send(await __host.ask('ask#1',actor,__host.args.name))
      ch.close()
    })
    const received=[]
    for await(const event of ch) received.push(event)
    await work
    return received
  `,{onAsk(sink,id,request) {
    requests++
    assert.equal(request.instructions,'工作流')
    setImmediate(()=>sink.askTurnEnded(id,'已完成'))
  }})
  assert.deepEqual(result,{status:'completed',artifact:['已完成']})
  assert.equal(requests,1)
})

test('unavailable host APIs, imports and ambient transport even for raw engine scripts',async t=>{
  const result=await execute(t,`
    const names=['process','Deno','require','Buffer','fetch','WebSocket','Worker','XMLHttpRequest',
      'WebAssembly','__send','__finish','console','std','os']
    const present=names.filter(name=>globalThis[name]!==undefined)
    for(const name of ['node:fs','node:net','node:child_process','node:wasi','std','os']) {
      try { await import(name); present.push(name) } catch {}
    }
    return present
  `)
  assert.deepEqual(result,{status:'completed',artifact:[]})
})

test('generated entry is data only and only the approved WASM executes it',async t=>{
  const cwd=await isolated(t),runId='entry'
  const source=renderChildEntry({run:{id:runId},lowered:'return 42'},{runId})
  const target=writeChildEntryFile({cwd,runId,source})
  await writeFile(target.path,'throw Error("Node evaluated entry source");\\n'+source)
  const child=spawn(process.execPath,[...portableChild(cwd).argsPrefix,target.path],{cwd,windowsHide:true,stdio:['pipe','pipe','pipe']})
  const closed=once(child,'close')
  let output='',error=''
  child.stdout.on('data',data=>output+=data)
  child.stderr.on('data',data=>error+=data)
  child.stdin.end()
  assert.equal((await closed)[0],0,error)
  assert.deepEqual(JSON.parse(output),{kind:'complete',ok:true,value:42})
})

test('oversized guest buffers are refused without exhausting the Node host',async t=>{
  const result=await execute(t,`
    try { return new ArrayBuffer(128*1024*1024).byteLength }
    catch { return 'limit' }
  `)
  assert.deepEqual(result,{status:'completed',artifact:'limit'})
})

test('cancel a live actor request before the next stage',async t=>{
  const abort=new AbortController()
  let requested=false
  const result=await execute(t,`
    const actor=__host.createActor('actor#1','wait')
    await __host.ask('ask#1',actor,'wait')
    return 'unexpected'
  `,{signal:abort.signal,onAsk() { requested=true; setImmediate(()=>abort.abort('user')) }})
  assert.equal(requested,true)
  assert.equal(result.status,'stopped')
  assert.equal(result.reason,'user')
})

test('host deadline terminates a busy child and an isolated successor still runs',async t=>{
  const result=await execute(t,'for(;;){}',{timeoutMs:500})
  assert.equal(result.status,'stopped')
  assert.equal(result.reason,'interrupted')
  assert.match(JSON.stringify(result),/timeout/i)
  assert.deepEqual(await execute(t,'return 1'),{status:'completed',artifact:1})
})

test('Gloom reports a permanently stalled script without waiting for the deadline',async t=>{
  const result=await execute(t,'await new Promise(()=>{})')
  assert.equal(result.status,'errored')
  assert.match(JSON.stringify(result),/stalled/i)
})
