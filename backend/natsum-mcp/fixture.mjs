// Isolated SDK peer for lifecycle, metadata filtering and HTTP tests. Never reads user state.
import { createServer } from 'node:http'
import { sdk } from './sdk.mjs'
import { exampleServer } from './demo.mjs'
const { StdioServerTransport } = sdk('server/stdio')
const { StreamableHTTPServerTransport } = sdk('server/streamableHttp')

const empty = {type:'object',properties:{},additionalProperties:false}
const extras = [
  {tool:{name:'slow',inputSchema:empty}, call: async (_,ctx) => {
    await new Promise(resolve=>{
      const timer = setTimeout(resolve,15000)
      ctx.signal.addEventListener('abort',()=>{ clearTimeout(timer); resolve() },{once:true})
    })
    return {content:[{type:'text',text:'finished'}]}
  }},
  {tool:{name:'private',inputSchema:empty,_meta:{ui:{visibility:['app']}}}, call: async () => ({content:[]})},
]
if (process.argv.includes('--http')) {
  const server = createServer(async (req,res) => {
    if (req.method !== 'POST' || req.url !== '/mcp') { res.writeHead(405).end(); return }
    const transport = new StreamableHTTPServerTransport({sessionIdGenerator:undefined,enableJsonResponse:true})
    const mcp = exampleServer(extras)
    res.on('close',()=>void mcp.close())
    await mcp.connect(transport)
    await transport.handleRequest(req,res)
  })
  server.listen(0,'127.0.0.1',()=>process.stdout.write(String(server.address().port)+'\n'))
} else {
  await exampleServer(extras).connect(new StdioServerTransport())
}
