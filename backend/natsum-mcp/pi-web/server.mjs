import {createServer} from 'node:http'
import {pathToFileURL} from 'node:url'
import localWeb from './extension.ts'
import {sdk,validator} from '../sdk.mjs'

const {Server} = sdk('server/index')
const {StreamableHTTPServerTransport} = sdk('server/streamableHttp')
const {ListToolsRequestSchema,CallToolRequestSchema} = sdk('types')
const tools=new Map()
localWeb({
  registerTool(tool){tools.set(tool.name,{...tool,validate:validator(tool.parameters)})},
  // The standalone MCP server uses the tool implementations without installing a Pi session hook.
  on(){},
})

export function describePiWebTools(){
  return [...tools.values()].map(tool=>({
    name:tool.name,description:tool.description,inputSchema:tool.parameters,
    // A search gateway timeout can still lead to a successful provider
    // fallback. ZCode's per-tool metadata keeps its normal startup deadline.
    ...(process.env.NATSUM_WEB_MCP_CLIENT==='zcode'&&['web_search','web_fetch'].includes(tool.name)
        ?{_meta:{timeoutMs:180_000}}:{}),
    annotations:{title:tool.label,readOnlyHint:true,destructiveHint:false,openWorldHint:true}
  }))
}

function mcpServer(){
  const mcp=new Server({name:'pi-web',version:'1.0.0'},{capabilities:{tools:{}}})
  mcp.setRequestHandler(ListToolsRequestSchema,async()=>({tools:describePiWebTools()}))
  mcp.setRequestHandler(CallToolRequestSchema,async({params},context)=>{
    const tool=tools.get(params.name)
    if(!tool||!tool.validate(params.arguments))return {isError:true,content:[{type:'text',text:'网页工具参数无效'}]}
    try {
      const result=await tool.execute('',params.arguments,context.signal)
      return {content:result.content}
    } catch(error){
      return {isError:true,content:[{type:'text',text:error instanceof Error?error.message:'请求网页工具失败'}]}
    }
  })
  return mcp
}

export function createPiWebService(){
  return createServer(async(req,res)=>{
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
      const transport=new StreamableHTTPServerTransport({sessionIdGenerator:undefined,enableJsonResponse:true})
      const mcp=mcpServer()
      res.once('close',()=>void mcp.close())
      await mcp.connect(transport)
      await transport.handleRequest(req,res,payload)
    }catch{
      if(!res.headersSent)res.writeHead(400)
      res.end()
    }
  })
}

if(process.argv[1]&&pathToFileURL(process.argv[1]).href===import.meta.url){
  if(process.argv[2]!=='--serve')throw Error('请通过 --serve 可选端口 启动本机 Pi 网页 MCP 服务。')
  const port=Number(process.argv[3]??13968)
  if(!Number.isInteger(port)||port<1024||port>65535)throw Error('端口范围为 1024–65535')
  const server=createPiWebService()
  server.once('error',err=>{console.error(err.message);process.exitCode=1})
  server.listen(port,'127.0.0.1',()=>console.log('Pi web MCP http://127.0.0.1:'+port+'/mcp'))
}
