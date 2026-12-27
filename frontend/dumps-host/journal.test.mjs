// Real, pinned DSH wire validators, assistant replay, and statistics reducers.
// This test reads the carrier source directly; no packaged assets or model required.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
import {runInNewContext} from 'node:vm'
import {setImmediate} from 'node:timers/promises'
import test from 'node:test'

const require=createRequire(new URL('../gloom-app/package.json',import.meta.url))
const src=readFileSync(new URL('./public/transport.js',import.meta.url),'utf8')
const api=require('esbuild').buildSync({
  stdin:{contents:[
    "export {foldEvent,stepMetrics} from './dsh-experimental-client-ui-stats/src/client/stats-fold.ts'",
    "export {aggregateTurn} from './dsh-experimental-client-ui-stats/src/client/stats-aggregate.ts'",
    "export {ClientAssistantStream} from './dsh-api-session-controller/src/client/sessions/assistant-stream.ts'",
    "export {assertSessionWireEvent} from './dsh-api-session-controller/src/client/session-wire-event.ts'",
  ].join('\n'),resolveDir:fileURLToPath(new URL('../../runtime/deps/dsh/node_modules/@deepseek-ai/',import.meta.url))},
  bundle:true,write:false,format:'cjs',platform:'node',
})
const target={exports:{}}
runInNewContext(api.outputFiles[0].text,{module:target,exports:target.exports,require})
const {foldEvent,stepMetrics,aggregateTurn,ClientAssistantStream,assertSessionWireEvent}=target.exports

async function replay(turns) {
  const client=new ClientAssistantStream(), states=new Map(), events=[]
  const scope='natsum.dumps.v1',sessionId='stats-session'
  let receive
  const window={
    NatsumNativeRemoteFactory(){return {dispose(){}}},
    NatsumPort:{start(){},postMessage(){},addEventListener(type,callback){if(type==='message')receive=callback}},
  }
  runInNewContext(src,{window,crypto,AbortController,addEventListener(){},localStorage:{setItem(){}}})
  const update=turn=>receive({data:{scope,type:'view',view:{root:'/fixture',sessionId,turns:[turn],models:[],mode:{}}}})
  update(turns[0])
  const ctrl=new AbortController()
  const stream=window.__DUMPS_TRANSPORT__.rpc.open('/api','session/follow',{args:[{sessionId,assistantStream:true}]},ctrl.signal)
  const fold=({event})=>{
    const n=event.data.step
    if(n)states.set(n,foldEvent(states.get(n),event))
  }
  const durable=entry=>{
    assertSessionWireEvent(entry.event)
    assert.equal(entry.event.seq,events.length)
    events.push(entry.event)
  }
  let revision=0
  const pump=(async()=>{
    for await(const row of stream){
      if(row.type==='snapshot'){
        assert.equal(events.length,0)
        row.records.forEach(durable)
        client.replace(row.records,row.assistantStream).forEach(fold)
        continue
      }
      if(row.type==='event')durable(row)
      else assert.equal(row.frame.revision,++revision)
      const result=row.type==='event'?client.acceptDurable(row):client.acceptFrame(row.frame)
      assert.notEqual(result?.type,'rebaseline')
      if(result?.entry)fold(result.entry)
    }
  })()
  await setImmediate()
  for(const next of turns.slice(1)){
    update(next)
    await setImmediate()
  }
  ctrl.abort()
  await pump
  const steps=[...states.values()].map(stepMetrics)
  return {events,steps,total:aggregateTurn(1,steps)}
}

const prefix='正在读取 🪐', first={callId:'call-first',state:'completed',startedAt:1100,endedAt:1550,
  firstTokenAt:1200,durationMs:450,toolCallIds:['read-a','read-b'],usage:{prompt_tokens:15900,completion_tokens:121,cached_tokens:40}}
const second={callId:'call-final',state:'completed',startedAt:1680,endedAt:2020,
  firstTokenAt:1880,durationMs:340,usage:{prompt_tokens:16000,completion_tokens:34,cached_tokens:15900}}
const tool={name:'Bash',id:'read-a',state:'succeeded',started:1570,ended:1660,answerOffset:prefix.length,result:'123456'}
const sibling={...tool,id:'read-b',started:1580,ended:1650}
const base={id:'turn',model:'demo',provider:'local',state:'running',text:'Read the file',started:1000,answer:''}
const open={...first,state:'running',endedAt:undefined,usage:{}}
const settled={...base,state:'completedSuccess',ended:2050,answer:prefix+'123456',tools:[tool,sibling],
  usage:{prompt_tokens:31900,completion_tokens:155,cached_tokens:15940},modelCalls:[first,second]}

test('one streaming subscription settles both steps exactly once, like reopening history',async()=>{
  const started={...base,answer:prefix,modelCalls:[open]}
  const dispatched={...started,modelCalls:[first],tools:[tool,sibling].map(x=>({...x,state:'running',ended:undefined}))}
  const next={...dispatched,tools:[tool,sibling],modelCalls:[first,{...second,state:'running',endedAt:undefined,usage:{}}]}
  const live=await replay([base,started,dispatched,{...dispatched,tools:[dispatched.tools[0],sibling]},next,
    {...next,answer:prefix+'12'},{...next,answer:settled.answer},settled,settled])
  const history=await replay([settled])
  assert.deepEqual(live.steps,history.steps)
  assert.equal(live.total.aborted,false)
  assert.equal(live.total.running,false)
  assert.equal(live.total.context,16000)
  assert.equal(live.total.output,155)
  assert.equal(live.total.cacheRead,15940)
  assert.equal(live.total.model,790)
  assert.equal(live.total.ttft,300)
  assert.equal(live.total.tool,160)
  assert.deepEqual(live.steps.map(s=>[s.answer,s.output,s.context,s.ttft]),[[prefix,121,15900,100],['123456',34,16000,200]])
})

test('legacy usage belongs to the last step only; a tool-only turn has no empty final step',async()=>{
  const legacy={...settled,modelCalls:undefined,tools:[tool]}
  const live=await replay([{...base,answer:prefix,tools:[tool]},legacy])
  assert.equal(live.total.aborted,false)
  assert.equal(live.total.output,155)
  assert.deepEqual(live.steps.map(s=>s.output),[null,155])
  const only=await replay([{...legacy,answer:prefix,usage:undefined}])
  assert.equal(only.steps.length,1)
  assert.equal(only.total.aborted,false)
  assert.equal(only.total.output,null)
  assert.equal(only.total.context,null)
})

test('call identity wins over step number, cache buckets do not overlap, missing usages stay unknown',async()=>{
  const measured=await replay([{...settled,tools:[{...tool,step:2}],modelCalls:[open,first,{...second,
    usage:{input_tokens:40,output_tokens:10,cache_read_input_tokens:100,cache_creation_input_tokens:20}}]}])
  assert.equal(measured.steps.length,2)
  assert.equal(measured.steps[0].calls[0].callId,'read-a')
  assert.equal(measured.total.context,160)
  assert.equal(measured.total.output,131)
  const missing=await replay([{...settled,modelCalls:[first,{...second,usage:{}}]}])
  assert.equal(missing.steps[1].output,null)
  assert.equal(missing.total.output,121)
})

test('a late background result updates the original tool without replaying the next step',async()=>{
  const running={...settled,tools:[{...tool,state:'running',ended:undefined},sibling],
    state:'running',ended:undefined,modelCalls:[first,{...second,state:'running',endedAt:undefined}]}
  const live=await replay([running,{...running,tools:[tool,sibling]},settled])
  const reopened=await replay([settled])
  assert.deepEqual(live.steps,reopened.steps)
  assert.equal(live.steps[0].endTime,second.startedAt)
  assert.equal(live.steps[0].wall,580)
  assert.equal(live.steps[0].toolPending,0)
  assert.equal(live.total.tool,160)
  assert.equal(live.events.filter(event=>event.type==='step/start').length,2)
})

test('legacy single-call clocks exclude CLI teardown and keep full wall time',async()=>{
  const old={...base,state:'completedSuccess',answer:'done',ended:2050,
    usage:{time_to_first_token:.2,total_time:.6,completion_tokens:16}}
  const {total}=await replay([old])
  assert.equal(total.ttft,200)
  assert.equal(total.model,600)
  assert.equal(total.wall,1050)
})
