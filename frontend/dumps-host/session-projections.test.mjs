// Exercise the installed DSH consumer directly, without starting an actor or a model.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
import {runInNewContext} from 'node:vm'
import test from 'node:test'

const require=createRequire(new URL('../gloom-app/package.json',import.meta.url))
const src=readFileSync(new URL('./public/transport.js',import.meta.url),'utf8')
const api=require('esbuild').buildSync({
  entryPoints:[fileURLToPath(new URL('../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-api-session-controller/src/client/sessions/manager.ts',import.meta.url))],
  nodePaths:[fileURLToPath(new URL('../gloom-app/node_modules/',import.meta.url))],
  alias:{'@deepseek-ai/dsh-client-store':fileURLToPath(new URL('../references/dumps/packages/client/store/src/client/index.ts',import.meta.url))},
  bundle:true,write:false,platform:'node',format:'esm',
})
const {SessionManager}=await import('data:text/javascript;base64,'+Buffer.from(api.outputFiles[0].contents).toString('base64'))

test('DSH restores plan, preset and title from a non-DSH session without materializing an actor',async()=>{
  let receive
  const window={
    NatsumNativeRemoteFactory(){return {dispose(){}}},
    NatsumPort:{start(){},postMessage(){},addEventListener(type,callback){if(type==='message')receive=callback}},
  }
  runInNewContext(src,{window,crypto,AbortController,addEventListener(){},localStorage:{setItem(){}}})
  const view={root:'/fixture',sessionId:'current',turns:[],sessions:[{id:'saved',title:'Previous'}],
    models:[],mode:{preset:'standard',plan:{active:true,pending:false}}}
  receive({data:{scope:'natsum.dumps.v1',type:'view',view}})
  const rpc=window.__DUMPS_TRANSPORT__.rpc
  const projections=(query,signal)=>rpc.call('/api','session/projections',{args:[query]},signal)
  const manager=new SessionManager({session:{projections}})
  for(const id of ['current','saved','missing'])await manager.refreshProjections(id)
  assert.equal(manager.projectionValues('current').plan.active,true)
  assert.equal(manager.projectionValues('current').agentPreset,'standard')
  assert.equal(manager.projectionValues('saved').title,'Previous')
  assert.equal((await projections({sessionId:'missing'})).value,null)
  await manager.dispose()
})

