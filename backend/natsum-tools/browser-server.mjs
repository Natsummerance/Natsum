// Natsum 内置浏览器控制 MCP 服务：直接内置 microsoft/playwright-mcp（Apache-2.0），
// 用其库接口 createConnection 在进程内创建浏览器上下文，经无会话 JSON 响应模式
// 暴露给各内核（与 pi-web 相同的 streamable-http 形态）。浏览器优先使用
// playwright 缓存的 headless chromium；NATSUM_BROWSER_CHANNEL=chrome 时改用系统 Chrome。
import {createServer} from 'node:http'
import {mkdtemp} from 'node:fs/promises'
import {rmdirSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {createConnection} from '@playwright/mcp'
import {sdk} from '../natsum-mcp/sdk.mjs'

const {StreamableHTTPServerTransport} = sdk('server/streamableHttp')

const CHANNEL=process.env.NATSUM_BROWSER_CHANNEL||''
export async function createBrowserService(){
 const outputDir=await mkdtemp(join(tmpdir(),'natsum-browser-'))
 // 只回收这个实例创建的空目录。截图、下载和其他工具输出交给用户保留。
 const releaseEmptyDir=()=>{
  process.off('exit',releaseEmptyDir)
  try{rmdirSync(outputDir)}catch(error){
   if(!['ENOENT','ENOTEMPTY','EEXIST'].includes(error.code))console.warn('浏览器临时目录清理失败',error.code)
  }
 }
 process.once('exit',releaseEmptyDir)
 const config={
  browser:{
   browserName:'chromium',
   headless:true,
   ...(CHANNEL?{launchOptions:{channel:CHANNEL}}:{}),
   contextOptions:{viewport:{width:1280,height:800}},
  },
  outputDir,
  imageResponses:'allow',
  snapshot:{mode:'full'},
  console:{level:'error'},
  filePaths:'relative',
 }
 // 连接持有浏览器上下文：所有请求共享同一个上下文（导航后再点击才有效）。
 const mcp=await createConnection(config).catch(error=>{releaseEmptyDir();throw error})
 let queue=Promise.resolve()
 const server=createServer(async(req,res)=>{
  const expected='127.0.0.1:'+req.socket.localPort
  if(req.headers.host!==expected||req.headers.origin||req.headers['sec-fetch-site']){
   res.writeHead(403).end();return
  }
  if(req.url!=='/mcp'||req.method!=='POST'){res.writeHead(405).end();return}
  if(!req.headers['content-type']?.startsWith('application/json')){res.writeHead(415).end();return}
  let size=0
  const input=[]
  try{
   for await(const part of req){
    size+=part.length
    if(size>32768){res.writeHead(413).end();return}
    input.push(part)
   }
   const payload=JSON.parse(Buffer.concat(input).toString('utf8'))
   // 无会话传输每个请求新建，但共享同一个持久 mcp 连接；串行化避免并发替换传输。
   // SDK 协议同一时刻只允许一个传输：先 close 旧传输再 connect（工具注册表与
   // 浏览器上下文在 close 后保留）。
   queue=queue.then(async()=>{
    const transport=new StreamableHTTPServerTransport({sessionIdGenerator:undefined,enableJsonResponse:true})
    res.once('close',()=>void transport.close())
    await mcp.close()
    await mcp.connect(transport)
    await transport.handleRequest(req,res,payload)
   }).catch(error=>{
    if(!res.headersSent)res.writeHead(500)
    res.end(JSON.stringify({jsonrpc:'2.0',error:{code:-32603,message:error instanceof Error?error.message:'浏览器服务失败'}}))
   })
   await queue
  }catch{
   if(!res.headersSent)res.writeHead(400)
   res.end()
  }
 })
 server.once('close',()=>void mcp.close().then(releaseEmptyDir,releaseEmptyDir))
 return server
}