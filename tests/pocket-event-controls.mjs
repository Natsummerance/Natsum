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
  const request=async(action,params)=>{
    assert.equal(action,'gloom')
    calls.push(params)
    if(options.hold && params.method.startsWith('subscribe') && params.executor==='dsh')await gate
    const one=row=>params.method.startsWith('subscribe') ? {id:row.id,cursor:7}
      : params.method.startsWith('poll') ? {events:[],cursor:row.after,closed:false} : {closed:true}
    const value=params.method.endsWith('Batch') ? params.args.map((row,i)=>options.fail && params.method==='subscribeBatch' && i===0 ?
      {status:409,error:{code:'blocked',message:'independent'}} : {value:one(row)}) : one(params.args[0])
    return Response.json({value})
  }
  const bridge=createNatsumServiceBridge({batchEvents:options.desktop?true:'web-remote-replayable',request,
    onError:e=>errors.push(e.code),executor:()=>route,watchExecutor:listener=>{listeners.add(listener);return ()=>listeners.delete(listener)}})
  return {bridge,calls,errors,release,switch(){route='pi';for(const fn of listeners)fn()}}
}
const event=(bridge,name='agent')=>bridge.service(name).onDidChange(()=>{})
const controls=(calls,method)=>calls.filter(c=>c.method.startsWith(method))
const ids=rows=>rows.flatMap(p=>p.args.map(x=>x.id)).sort()
{
  const {bridge,calls,errors,release}=fixture({hold:true})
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
{
  const {bridge,calls,errors,release,switch:change}=fixture({hold:true})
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
{
  const {bridge,calls,errors}=fixture({fail:true})
  event(bridge);event(bridge);await bridge.service('agent').initialize()
  bridge.dispose();await tick()
  assert.deepEqual(errors,['blocked'])
  assert.deepEqual(ids(controls(calls,'unsubscribe')),[calls[0].args[1].id])
  assert.equal(calls.at(-1).method,'unsubscribe')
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
console.log('Pocket subscription ACK, route, disposal, item isolation and desktop checks passed')
