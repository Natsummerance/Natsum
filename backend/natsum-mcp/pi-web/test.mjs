import test from 'node:test'
import assert from 'node:assert/strict'
import {once} from 'node:events'
import {createRequire} from 'node:module'
import {sdk} from '../sdk.mjs'
import {createPiWebService} from './server.mjs'
import {fetchWeb,searchWeb} from './local-web-core.mjs'
import {webProviderDirectory} from '../../../frontend/gloom-app/packages/web/src/natsum-web-providers.ts'

test('only explicitly enabled MCP capabilities appear in the provider picker',()=>{
  const search={originalName:'web_search',inputSchema:{properties:{query:{type:'string'}}}}
  const fetchTool={originalName:'web_fetch',inputSchema:{properties:{url:{type:'string'}}}}
  const row={id:'pi-web',enabled:true,tools:[search,fetchTool]}
  const info={id:'mcp-pi-web',title:'Pi 网页工具'}
  assert.deepEqual(webProviderDirectory({servers:[{...row,enabled:false}]}),{search:[],fetch:[]})
  assert.deepEqual(webProviderDirectory({servers:[{...row,tools:[search]}]}),{search:[info],fetch:[]})
  assert.deepEqual(webProviderDirectory({servers:[row]}),{search:[info],fetch:[info]})
  assert.throws(()=>webProviderDirectory({servers:[],configError:'配置无效'}),/配置无效/)
})

test('real MCP handshake and tool discovery over loopback, with no internet calls',async t=>{
  const service=createPiWebService()
  service.listen(0,'127.0.0.1')
  await once(service,'listening')
  t.after(()=>{service.closeAllConnections();service.close()})
  const {Client}=sdk('client/index')
  const {StreamableHTTPClientTransport}=sdk('client/streamableHttp')
  const client=new Client({name:'fixture',version:'1'})
  const url=new URL('http://127.0.0.1:'+service.address().port+'/mcp')
  await client.connect(new StreamableHTTPClientTransport(url))
  t.after(()=>client.close())
  const result=await client.listTools()
  assert.deepEqual(result.tools.map(x=>x.name),['web_search','web_fetch'])
  assert.equal((await client.callTool({name:'web_fetch',arguments:{url:'http://127.0.0.1/'}})).isError,true)
  assert.equal((await client.callTool({name:'web_search',arguments:{query:''}})).isError,true)
  assert.equal((await fetch(url,{method:'POST',headers:{origin:'https://example.invalid'}})).status,403)
})

test('all-engine failures retain their reason and fail instead of claiming no results',async t=>{
  const original=globalThis.fetch
  const destinations=[]
  globalThis.fetch=async value=>{destinations.push(String(value));return new Response('fixture unavailable',{status:503})}
  t.after(()=>{globalThis.fetch=original})
  await assert.rejects(searchWeb({query:'unique fixture network failure',limit:1}),/搜索服务未能完成查询：.*HTTP 503/)
  assert.ok(destinations.length>0)
  assert.ok(destinations.every(value=>['www.bing.com','cn.bing.com','html.duckduckgo.com','lite.duckduckgo.com','www.so.com'].includes(new URL(value).hostname)),destinations)
})

test('public reader accepts headerless UTF-8 but retains binary and HTTP errors',async t=>{
  const client=createRequire(new URL('../../../frontend/gloom-app/package.json',import.meta.url))('undici')
  const original=client.fetch
  t.after(()=>{client.fetch=original})
  t.mock.method(globalThis,'fetch',async()=>{throw Error('incompatible global fetch')})
  let serial=0
  function read(bytes,headers={},status=200){
    client.fetch=async(_url,options)=>{
      assert.equal(options.redirect,'manual')
      assert.ok(options.dispatcher)
      return new Response(typeof bytes==='string'?Buffer.from(bytes):bytes,{headers,status})
    }
    return fetchWeb({url:'https://93.184.216.34/owned-reader-'+(++serial)})
  }
  const html='<!doctype html><html><body><article><p>Reader body 37.</p></article></body></html>'
  const clean=await read(html)
  assert.match(clean.content,/Reader body 37/)
  assert.doesNotMatch(clean.content,/<article>/)
  assert.match((await read('公开文本 42')).content,/公开文本 42/)
  assert.match((await read(html,{'Content-Type':'Text/HTML; charset=UTF-8'})).content,/Reader body/)
  await assert.rejects(read('not a text file',{'Content-Type':'application/octet-stream'}),/cannot read/)
  await assert.rejects(read(new Uint8Array([0xff,0xab])),/cannot read/)
  await assert.rejects(read('header\u0000body'),/cannot read/)
  await assert.rejects(read('',{},403),/HTTP 403/)
})
