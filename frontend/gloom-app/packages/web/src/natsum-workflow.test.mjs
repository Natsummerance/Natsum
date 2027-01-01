import test from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {fileURLToPath} from 'node:url'

// Keep the original Gloom reducer in the test. Only replace the host transport.
const {outputFiles} = await build({
  entryPoints:[fileURLToPath(new URL('./natsum-workflow/index.ts',import.meta.url))],
  bundle:true,platform:'node',format:'esm',target:'node20',write:false,
  plugins:[{name:'workspace',setup(builder){
    builder.onResolve({filter:/natsum-workspace\.js$/},()=>({path:'fixture',namespace:'host'}))
    builder.onLoad({filter:/.*/,namespace:'host'},()=>({contents:
      'export const localValue=(_,q)=>globalThis.readWorkflowFixture(q.method,q.args[0]);export const requestLocal=()=>{throw Error("unexpected write")}'
    }))
  }}]
})
const {workflowProjectionFor}=await import('data:text/javascript;base64,'+Buffer.from(outputFiles[0].contents).toString('base64'))
const job={runId:'dwfrun-a',toolCallId:'call-a',label:'First',status:'running'}
const directory='conversationWorkflowRunsV4'
const event=(sequence,type,payload={})=>({sequence,type,payload})

test('the native workflow directory is replayed page by page, starting at event zero',async t=>{
  const owner={id:'one'},cursors=[]
  const projection=workflowProjectionFor(()=>owner,()=>{})
  t.after(()=>{projection.dispose();delete globalThis.readWorkflowFixture})
  let completed=false
  globalThis.readWorkflowFixture=async(method,query)=>{
    assert.equal(query.sessionId,owner.id)
    if(method===directory)return {runs:[{...job,status:completed?'completed':'running'}]}
    assert.equal(method,'conversationWorkflowRunEventsV4')
    assert.equal(query.runId,job.runId)
    cursors.push(query.afterSequence)
    if(query.afterSequence===undefined)return {events:[event(0,'run-started')],hasMore:true}
    if(query.afterSequence===0)return {events:[event(1,'actor-created',{name:'Reader',actor:{siteId:'actor#1',ordinal:1}})],hasMore:false}
    return {events:[event(2,'run-settled',{status:'completed'})],hasMore:false}
  }
  await projection.refresh()
  const first=projection.snapshot().workflowRuns.runs[0]
  assert.equal(first.toolCallId,job.toolCallId)
  assert.equal(first.actors.length,1)
  assert.deepEqual(first.nodes,[])
  completed=true
  await projection.refresh()
  await projection.refresh()
  assert.equal(projection.snapshot().workflowRuns.runs[0].status,'completed')
  assert.deepEqual(cursors,[undefined,0,1])
})

test('a directory without a journal never reaches the card, and projected DSH runs stay intact',async t=>{
  let owner={id:'first'}
  const projection=workflowProjectionFor(()=>owner,()=>{})
  t.after(()=>{projection.dispose();delete globalThis.readWorkflowFixture})
  const dsh={...job,status:'completed',nodes:[],actors:[],usage:{spentTokens:7,nodesUsed:0},lastEventSequence:2}
  let events=0
  globalThis.readWorkflowFixture=async(method,query)=>{
    if(method===directory)return query.sessionId==='first'?{runs:[job]}:{revision:4,runs:[dsh]}
    events++
    throw Error('not ready')
  }
  await projection.refresh()
  assert.deepEqual(projection.snapshot().workflowRuns.runs,[])
  owner={id:'other'}
  assert.deepEqual(projection.snapshot(),{})
  await projection.refresh()
  assert.deepEqual(projection.snapshot().workflowRuns,{revision:4,runs:[dsh]})
  assert.equal(events,1)
})

test('switching chats while a journal is loading discards its late reply',async t=>{
  let owner={id:'first'},complete
  const projection=workflowProjectionFor(()=>owner,()=>{})
  t.after(()=>{projection.dispose();delete globalThis.readWorkflowFixture})
  const pending=new Promise(resolve=>{complete=resolve})
  globalThis.readWorkflowFixture=async(method,query)=>{
    if(method===directory)return {runs:query.sessionId==='first'?[job]:[]}
    return pending
  }
  const first=projection.refresh()
  await new Promise(resolve=>setImmediate(resolve))
  owner={id:'second'}
  await projection.refresh()
  complete({events:[event(0,'run-started')],hasMore:false})
  await first
  assert.deepEqual(projection.snapshot().workflowRuns.runs,[])
})
