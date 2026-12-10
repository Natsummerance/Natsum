import test from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
const require = createRequire(import.meta.url)
const esbuild = require('esbuild')
const { outputFiles } = await esbuild.build({entryPoints:[new URL('./natsum-chat.ts', import.meta.url).pathname],
  bundle:true, platform:'node', format:'esm', target:'node20', write:false})
const { createChat } = await import('data:text/javascript;base64,'+Buffer.from(outputFiles[0].contents).toString('base64'))

test('workspace search projects saved results, opens the selected session, and rejects foreign scope', async t => {
  const oldFetch=globalThis.fetch
  t.after(()=>{globalThis.fetch=oldFetch})
  const calls=[]
  const saved={id:'synthetic-session',title:'Saved title',createdAt:100,updatedAt:200,turnCount:1,
    searchSnippet:'test keyword answer',searchSnippets:['test keyword answer']}
  const turn={id:'synthetic-turn',text:'Saved title',answer:'test keyword answer',reasoning:'not searchable',
    model:'fixture',started:100,ended:200,state:'completedSuccess'}
  globalThis.fetch=async (_url,options)=>{
    const request=JSON.parse(options.body); calls.push(request)
    if(request.op==='list')return Response.json({value:{sessions:[saved]}})
    if(request.op==='search')return Response.json({value:{sessions:request.query==='keyword'?[saved]:[],total:1,hasMore:false}})
    if(request.op==='load')return Response.json({value:{id:'synthetic-session',turns:[turn]}})
    // listTaskList 合并项目树、restoreList 合并任务元数据、轮询读取运行时状态。
    if(request.service==='project'&&request.method==='readTree')return Response.json({value:{projects:[],tasks:[]}})
    if(request.service==='tasks'&&request.method==='listTaskMetas')return Response.json({value:[]})
    if(request.service==='runtime'&&request.method==='state')return Response.json({value:{pendingApprovals:[],pendingQuestions:[],activeJobs:0,historyRevision:0}})
    throw Error('unexpected fixture request')
  }
  const model={subscribeSelection:()=>()=>{},canSend:()=>false,getSelection:()=>undefined}
  const runtime=createChat({root:'/synthetic',historyEnabled:true,modesEnabled:false},model)
  t.after(()=>runtime.dispose())
  const params={kind:'all',workspaceScopes:'host',sortBy:'updated',search:'keyword',limit:10}
  const result=await runtime.windowControllerService.listTaskList(params)
  assert.equal(result.total,1);assert.equal(result.items[0].taskId,'synthetic-session')
  assert.equal(result.items[0].searchSnippet,'test keyword answer')
  assert.deepEqual(await runtime.windowControllerService.listTaskList({...params,workspaceScopes:[{workspacePath:'/different'}]}),
    {items:[],total:0,hasMore:false})
  runtime.chat.select('synthetic-session')
  for(let i=0;i<50&&runtime.getView().sessionId!=='synthetic-session';i++)await new Promise(r=>setTimeout(r,5))
  assert.equal(runtime.getView().sessionId,'synthetic-session')
  assert.equal(runtime.getView().rows.find(row=>row.kind==='assistantText').text,'test keyword answer')
  assert.equal((await runtime.windowControllerService.listTaskList({...params,search:'not searchable'})).total,0)
  assert.ok(calls.some(x=>x.op==='search'&&x.query==='keyword'))
})
