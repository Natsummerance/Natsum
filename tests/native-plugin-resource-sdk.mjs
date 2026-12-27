// Private stdio endpoint for the original Gloom viewer plugin. Use the SDK
// already present in the UI workspace, no user MCP services or credentials.
import {createRequire} from 'node:module'
import {appendFileSync} from 'node:fs'
const requireSdk=createRequire(new URL('../frontend/gloom-app/package.json',import.meta.url))
const {Server}=requireSdk('@modelcontextprotocol/sdk/server/index.js')
const {StdioServerTransport}=requireSdk('@modelcontextprotocol/sdk/server/stdio.js')
const {ListResourcesRequestSchema,ReadResourceRequestSchema,ListResourceTemplatesRequestSchema,
  SubscribeRequestSchema,UnsubscribeRequestSchema,ListToolsRequestSchema,CallToolRequestSchema}=requireSdk('@modelcontextprotocol/sdk/types.js')
const record=entry=>appendFileSync(process.argv[2],JSON.stringify(entry)+'\n')
const server=new Server({name:'natsum-resources',version:'1.0.0'},
  {capabilities:{resources:{subscribe:true,listChanged:true},tools:{}}})
const page={uri:'ui://e2e-mcp-viewer/resources.html',name:'SDK panel',mimeType:'text/html;profile=mcp-app'}
const article={uri:'fixture://documents/a',name:'Owner data',mimeType:'text/plain'}
let subscribed=false
server.setRequestHandler(ListResourcesRequestSchema,async({params})=>{
  record(['resources/list',params?.cursor??''])
  return params?.cursor==='more' ? {resources:[{...article,uri:'fixture://documents/b'}]} : {resources:[article,page],nextCursor:'more'}
})
server.setRequestHandler(ListResourceTemplatesRequestSchema,async()=>{
  record(['resources/templates/list'])
  return {resourceTemplates:[{uriTemplate:'fixture://documents/{id}',name:'Document',mimeType:'text/plain'}]}
})
server.setRequestHandler(ReadResourceRequestSchema,async({params:{uri}})=>{
  record(['resources/read',uri])
  if(uri===page.uri)return {contents:[{uri,mimeType:page.mimeType,text:'<!doctype html><html><body>SDK resource panel</body></html>'}]}
  if(uri!==article.uri)throw Error('Unknown fixture resource')
  if(subscribed){
    await server.sendResourceUpdated({uri})
    await server.sendResourceListChanged()
  }
  return {contents:[{uri,mimeType:article.mimeType,text:'private workspace sample'}]}
})
for(const [schema,start] of [[SubscribeRequestSchema,true],[UnsubscribeRequestSchema,false]]){
  server.setRequestHandler(schema,async({method,params:{uri}})=>{
    record([method,uri])
    if(uri!==article.uri)throw Error('Unknown fixture resource')
    subscribed=start
    return {}
  })
}
server.setRequestHandler(ListToolsRequestSchema,async()=>({tools:[{name:'wait_for_cancel',
  description:'Hold this local fixture until cancellation',inputSchema:{type:'object',properties:{}},
  annotations:{readOnlyHint:true},_meta:{ui:{visibility:['app']}}}]}))
server.setRequestHandler(CallToolRequestSchema,async({params:{name}},{signal})=>{
  if(name!=='wait_for_cancel')throw Error('Unknown fixture tool')
  record(['started',name])
  if(!signal.aborted)await new Promise(resolve=>signal.addEventListener('abort',resolve,{once:true}))
  record(['cancelled',name])
  return {content:[{type:'text',text:'cancelled'}],isError:true}
})
await server.connect(new StdioServerTransport())
