// A deterministic local MCP server for smoke checks. No file, account or network access.
import { sdk } from './sdk.mjs'
import { pathToFileURL } from 'node:url'
const { Server } = sdk('server/index')
const { StdioServerTransport } = sdk('server/stdio')
const { ListToolsRequestSchema, CallToolRequestSchema } = sdk('types')
const schema = properties => ({type:'object', properties, required:Object.keys(properties), additionalProperties:false})
const readOnly = {readOnlyHint:true, destructiveHint:false, openWorldHint:false, idempotentHint:true}
export function exampleServer(extra = []) {
  const server = new Server({name:'natsum-demo',version:'1.0.0'}, {capabilities:{tools:{}}})
  const tools = [
    {name:'add', description:'把给定的两个数字 a 与 b 相加并返回和。', annotations:readOnly,
      inputSchema:schema({a:{type:'number'},b:{type:'number'}}),outputSchema:schema({sum:{type:'number'}})},
    {name:'echo', description:'原样返回给定的文本 text。', annotations:readOnly, inputSchema:schema({text:{type:'string'}})},
    ...extra.map(t=>t.tool),
  ]
  server.setRequestHandler(ListToolsRequestSchema, async () => ({tools}))
  server.setRequestHandler(CallToolRequestSchema, async ({params:{name,arguments:args}},context) => {
    if (name === 'add' && Number.isFinite(args?.a) && Number.isFinite(args?.b) && Number.isFinite(args.a+args.b)) {
      const sum = args.a + args.b
      return {content:[{type:'text',text:String(sum)}],structuredContent:{sum}}
    }
    if (name === 'echo' && typeof args?.text === 'string') return {content:[{type:'text',text:args.text}]}
    const extraTool = extra.find(t=>t.tool.name === name)
    if (extraTool) return extraTool.call(args,context)
    return {isError:true,content:[{type:'text',text:'工具或参数无效'}]}
  })
  return server
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  await exampleServer().connect(new StdioServerTransport())
}
