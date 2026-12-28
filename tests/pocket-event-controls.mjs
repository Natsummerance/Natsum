// Exercise the actual Gloom proxy and web service channel without touching a running host.
import {createRequire} from 'node:module'
import assert from 'node:assert/strict'
import {setImmediate as tick} from 'node:timers/promises'
const web=new URL('../frontend/gloom-app/',import.meta.url)
const require=createRequire(new URL('package.json',web))
const {outputFiles}=await require('esbuild').build({entryPoints:[new URL('packages/web/src/natsum-service-channel.ts',web).pathname],
  bundle:true,platform:'node',format:'esm',write:false,target:'node22'})
const {createNatsumServiceBridge}=await import('data:text/javascript;base64,'+Buffer.from(outputFiles[0].contents).toString('base64'))
const fixture=(options={})=>{
  const calls=[], errors=[], listeners=new Set()
  let route='dsh', release
  const gate=new Promise(done=>{release=done})
  const request=async(action,params,signal)=>{
    assert.equal(action,'gloom')
    calls.push(params)
    if(options.transportFailure && params.method===options.transportFailure)throw new DOMException('test timeout','TimeoutError')
    if(options.hold && params.method.startsWith('subscribe') && params.executor==='dsh')await gate
    if(options.holdPoll && params.method==='pollBatch' && params.executor==='dsh'){
      options.pollStarted?.(signal)
      await gate
    }
    if(options.holdQuery && params.method==='readTree')await gate
    const one=row=>params.method.startsWith('subscribe') ? {id:row.id,cursor:7}
      : params.method.startsWith('poll') ? {events:[],cursor:row.after,closed:false} : {closed:true}
    const value=params.method.endsWith('Batch') ? params.args.map((row,i)=>options.refused && params.method==='subscribeBatch' ?
      {status:options.refused[i],error:{code:String(options.refused[i]),message:'access denied'}} :
      options.fail && params.method==='subscribeBatch' && i===0 ?
      {status:409,error:{code:'blocked',message:'independent'}} : {value:one(row)}) : one(params.args[0])
    return Response.json({value})
  }
  const bridge=createNatsumServiceBridge({batchEvents:options.desktop?true:options.native?'desktop-continuous':'web-remote-replayable',request,
    onError:e=>errors.push(e.name==='TimeoutError'?e.name:e.code),executor:()=>route,watchExecutor:listener=>{listeners.add(listener);return ()=>listeners.delete(listener)}})
  return {bridge,calls,errors,release,switch(){route='pi';for(const fn of listeners)fn()}}
}
const event=(bridge,name='agent')=>bridge.service(name).onDidChange(()=>{})
const controls=(calls,method)=>calls.filter(c=>c.method.startsWith(method))
const ids=rows=>rows.flatMap(p=>p.args.map(x=>x.id)).sort()
for(const native of [false,true]){
  const {bridge,calls,errors,release}=fixture({native,hold:true})
  for(let i=0;i<34;i++)event(bridge)
  event(bridge,'tasks');event(bridge,'fixture');event(bridge,'other')
  const request=bridge.service('agent').initialize()
  assert.equal(calls.length,0)
  await Promise.resolve()
  assert.deepEqual(calls.map(r=>[r.method,r.executor,r.args.length]),[
    ['subscribeBatch','dsh',32],['subscribeBatch','dsh',3],['subscribeBatch',undefined,2]])
  release();await request
  assert.equal(calls.at(-1).method,'initialize')
  bridge.dispose();await tick()
  assert.equal(new Set(calls.map(x=>x.attachmentId)).size,1)
  assert.deepEqual(ids(controls(calls,'subscribe')),ids(controls(calls,'unsubscribe')))
  assert.deepEqual(errors,[])
}
for(const native of [false,true]){
  const {bridge,calls,errors,release,switch:change}=fixture({native,hold:true})
  event(bridge);event(bridge);await Promise.resolve()
  change();await tick()
  assert.deepEqual(calls.map(x=>x.executor),['dsh','pi'])
  bridge.dispose();await tick()
  assert.equal(calls.at(-1).executor,'pi')
  release();await tick()
  assert.equal(calls.at(-1).executor,'dsh')
  assert.deepEqual(ids(controls(calls,'subscribe')),ids(controls(calls,'unsubscribe')))
  assert.deepEqual(errors,[])
}
for(const native of [false,true]){
  const {bridge,calls,errors}=fixture({native,fail:true})
  event(bridge);event(bridge);await bridge.service('agent').initialize()
  bridge.dispose();await tick()
  assert.deepEqual(errors,['blocked'])
  assert.deepEqual(ids(controls(calls,'unsubscribe')),[calls[0].args[1].id])
  assert.equal(calls.at(-1).method,'unsubscribe')
}
for(const transportFailure of ['subscribeBatch','pollBatch']){
  const {bridge,calls,errors}=fixture({native:true,transportFailure})
  for(const name of ['agent','tasks','agent'])event(bridge,name)
  await tick()
  if(transportFailure==='pollBatch')await new Promise(done=>setTimeout(done,80))
  assert.equal(controls(calls,transportFailure).length,1)
  assert.deepEqual(errors,['TimeoutError'],'one transport failure must not generate a toast for every observer')
  bridge.dispose();await tick()
}
{
  const {bridge,calls,errors}=fixture({native:true,refused:[401,403,409]})
  for(const name of ['agent','tasks','agent'])event(bridge,name)
  await tick()
  assert.deepEqual(errors,['401','403','409'],'individual refusals with identical text must reach their callers')
  assert.equal(calls.length,1)
  bridge.dispose();await tick()
  assert.equal(calls.length,1)
}
for(const desktop of [true,false]){
  const {bridge,calls}=fixture({desktop})
  const second=fixture({desktop})
  event(bridge);event(second.bridge)
  if(desktop)event(bridge)
  if(desktop)assert.equal(calls.length,2)
  await tick()
  assert(calls.every(r=>r.method==='subscribe'))
  assert.notEqual(calls[0].attachmentId,second.calls[0].attachmentId)
  bridge.dispose();second.bridge.dispose();await tick()
  assert.deepEqual(ids(controls(calls,'subscribe')),ids(controls(calls,'unsubscribe')))
}
{
  const {bridge,calls,errors,release}=fixture({holdPoll:true})
  const wait=ms=>new Promise(done=>setTimeout(done,ms))
  for(let i=0;i<35;i++)event(bridge)
  await wait(70)
  assert.deepEqual(controls(calls,'poll').map(r=>r.args.length),[32])
  event(bridge,'tasks')
  await bridge.service('agent').initialize()
  assert.equal(controls(calls,'initialize').length,1,'regular operations do not wait for slow event delivery')
  await wait(55)
  assert.equal(controls(calls,'poll').length,1)
  release()
  await tick()
  assert.deepEqual(controls(calls,'poll').map(r=>r.args.length),[32,4])
  assert.deepEqual(ids(controls(calls,'poll')),ids(controls(calls,'subscribe')))
  assert(controls(calls,'poll').every(r=>r.args.every(a=>a.after===7)))
  bridge.dispose();await tick()
  assert.deepEqual(errors,[])
}
for(const native of [false,true]){
  let signal
  const f=fixture({native,holdPoll:true,pollStarted:s=>{signal=s}})
  const one=event(f.bridge)
  event(f.bridge,'tasks')
  await new Promise(done=>setTimeout(done,80))
  assert.equal(signal.aborted,false)
  one.dispose()
  assert.equal(signal.aborted,false,'unsubscribing one observer must not drop a shared response')
  f.switch()
  assert.equal(signal.aborted,true,'switching the last observer releases the old in-flight request')
  f.release()
  await tick()
  f.bridge.dispose()
  await tick()
  assert.deepEqual(f.errors,[])
  assert.deepEqual(ids(controls(f.calls,'subscribe')),ids(controls(f.calls,'unsubscribe')))
}
for(const remote of [true,false]){
  if(remote)globalThis.window={__NATSUM_POCKET__:true,__NATSUM_BASE_PATH__:'/natsum/devices/'+'b'.repeat(32)+'/'}
  const {bridge,calls,release}=fixture({holdQuery:true})
  const project=bridge.service('project')
  const reads=Array.from({length:17},(_,i)=>project.readTree({id:i}))
  await tick()
  assert.equal(controls(calls,'readTree').length,remote?3:17)
  await bridge.service('agent').initialize()
  assert.equal(calls.at(-1).method,'initialize')
  release()
  await Promise.all(reads)
  assert.deepEqual(controls(calls,'readTree').map(row=>row.args[0].id),Array.from({length:17},(_,i)=>i))
  bridge.dispose()
  if(remote)delete globalThis.window
}
console.log('Native and Pocket subscription ACK, bounded reads, route, disposal, transport and item errors passed')
