// Natsum 内置 Computer Use MCP 服务：macOS 截屏与指针/键盘控制。
// 工具语义参照 anthropic-quickstarts/computer-use-demo（MIT）；实现见 computer-use.mjs。
import {deskDive} from './deskdive.mjs'
import {createServer} from 'node:http'
import {sdk} from '../natsum-mcp/sdk.mjs'

const {Server} = sdk('server/index')
const {StreamableHTTPServerTransport} = sdk('server/streamableHttp')
const {ListToolsRequestSchema,CallToolRequestSchema} = sdk('types')
const {computerScreenshot,computerClick,computerMove,computerScroll,computerType,computerKey,computerElements,computerAct} = await import('./computer-use.mjs')

const SCREENSHOT_DESCRIPTION='截取主屏并返回图片与像素/点尺寸。后续 computer_click 等工具的坐标使用本截图的像素坐标。'
const TOOLS=[
 {name:'computer_screenshot',description:SCREENSHOT_DESCRIPTION,inputSchema:{type:'object',additionalProperties:false,properties:{}},
  annotations:{title:'截屏',readOnlyHint:true,destructiveHint:false,openWorldHint:false},
  async execute(){
   const shot=await computerScreenshot()
   return {content:[
    {type:'image',data:shot.base64,mimeType:shot.mediaType},
    {type:'text',text:JSON.stringify({pixelSize:shot.pixelSize,points:shot.points,scale:shot.scale,note:shot.note})},
   ]}
  }},
 {name:'computer_click',description:'在屏幕像素坐标点击（左/右/中键，可双击）。坐标来自 computer_screenshot 的像素空间。',
  inputSchema:{type:'object',additionalProperties:false,required:['x','y'],properties:{
   x:{type:'number',description:'截图像素横坐标'},y:{type:'number',description:'截图像素纵坐标'},
   button:{type:'string',enum:['left','right','middle'],description:'按键，默认 left'},
   clickCount:{type:'integer',minimum:1,maximum:4,description:'点击次数，默认 1'}},
  },
  annotations:{title:'点击',readOnlyHint:false,destructiveHint:true,openWorldHint:false},
  async execute(args){return {content:[{type:'text',text:JSON.stringify(await computerClick(args))}]}}},
 {name:'computer_move',description:'把指针移动到屏幕像素坐标（不点击）。',
  inputSchema:{type:'object',additionalProperties:false,required:['x','y'],properties:{
   x:{type:'number',description:'截图像素横坐标'},y:{type:'number',description:'截图像素纵坐标'}},
  },
  annotations:{title:'移动指针',readOnlyHint:false,destructiveHint:false,openWorldHint:false},
  async execute(args){return {content:[{type:'text',text:JSON.stringify(await computerMove(args))}]}}},
 {name:'computer_scroll',description:'在指定坐标附近滚动；direction=up/down/left/right，amount 为行数。',
  inputSchema:{type:'object',additionalProperties:false,properties:{
   x:{type:'number',description:'截图像素横坐标，默认 0'},y:{type:'number',description:'截图像素纵坐标，默认 0'},
   direction:{type:'string',enum:['up','down','left','right'],description:'滚动方向，默认 down'},
   amount:{type:'integer',minimum:1,maximum:10,description:'滚动行数，默认 3'}},
  },
  annotations:{title:'滚动',readOnlyHint:false,destructiveHint:false,openWorldHint:false},
  async execute(args){return {content:[{type:'text',text:JSON.stringify(await computerScroll(args))}]}}},
 {name:'computer_type',description:'在当前焦点键入文本（System Events，支持 Unicode）。',
  inputSchema:{type:'object',additionalProperties:false,required:['text'],properties:{
   text:{type:'string',minLength:1,maxLength:4000,description:'要键入的文本'}},
  },
  annotations:{title:'键入文本',readOnlyHint:false,destructiveHint:true,openWorldHint:false},
  async execute(args){return {content:[{type:'text',text:JSON.stringify(await computerType(args))}]}}},
 {name:'computer_key',description:'按下按键或组合键：return/tab/escape/delete/backspace/方向键/home/end/pageup/pagedown/space、单字母，以及 cmd+c 等组合。',
  inputSchema:{type:'object',additionalProperties:false,required:['key'],properties:{
   key:{type:'string',minLength:1,maxLength:32,description:'按键名'}},
  },
  annotations:{title:'按键',readOnlyHint:false,destructiveHint:true,openWorldHint:false},
  async execute(args){return {content:[{type:'text',text:JSON.stringify(await computerKey(args))}]}}},
 {name:'computer_elements',description:'直读目标应用的辅助功能（AX）元素树：窗口→控件，含 role/title/value/全局点坐标/可执行动作；返回的 i 是元素索引，供 computer_click_element 与 computer_set_value 使用。app 为进程名，默认最前应用。比截图像素坐标循环更稳。',
  inputSchema:{type:'object',additionalProperties:false,properties:{
   app:{type:'string',minLength:1,maxLength:64,description:'目标进程名，默认最前应用'}},
  },
  annotations:{title:'读 AX 元素',readOnlyHint:true,destructiveHint:false,openWorldHint:false},
  async execute(args){return {content:[{type:'text',text:JSON.stringify(await computerElements(args))}]}}},
 {name:'computer_click_element',description:'按 computer_elements 返回的索引操作元素：优先 AXPress；元素无可执行动作时回退为元素中心 CGEvent 点击。',
  inputSchema:{type:'object',additionalProperties:false,required:['id'],properties:{
   id:{type:'integer',minimum:0,description:'computer_elements 返回的元素索引 i'},
   app:{type:'string',minLength:1,maxLength:64,description:'目标进程名，默认最前应用'}},
  },
  annotations:{title:'点击元素',readOnlyHint:false,destructiveHint:true,openWorldHint:false},
  async execute(args){return {content:[{type:'text',text:JSON.stringify(await computerAct({...args,action:'press'}))}]}}},
 {name:'computer_set_value',description:'按 computer_elements 返回的索引给元素直接写值（AXSetValue），例如文本框填字，避免逐字键入。',
  inputSchema:{type:'object',additionalProperties:false,required:['id','value'],properties:{
   id:{type:'integer',minimum:0,description:'computer_elements 返回的元素索引 i'},
   value:{type:'string',maxLength:4000,description:'要写入的值'},
   app:{type:'string',minLength:1,maxLength:64,description:'目标进程名，默认最前应用'}},
  },
  annotations:{title:'写元素值',readOnlyHint:false,destructiveHint:true,openWorldHint:false},
  async execute(args){return {content:[{type:'text',text:JSON.stringify(await computerAct({...args,action:'set'}))}]}}},
]

function computerMcpServer(extra){
 const mcp=new Server({name:'natsum-computer',version:'1.0.0'},{capabilities:{tools:{}}})
 mcp.setRequestHandler(ListToolsRequestSchema,async()=>({tools:[...TOOLS,...await extra()].map(({name,description,inputSchema,annotations})=>({name,description,inputSchema,annotations}))}))
 mcp.setRequestHandler(CallToolRequestSchema,async({params})=>{
  const tool=TOOLS.find(item=>item.name===params.name)??(await extra()).find(item=>item.name===params.name)
  if(!tool)return {isError:true,content:[{type:'text',text:'未知的 Computer Use 工具：'+params.name}]}
  try{return await tool.execute(params.arguments??{})}
  catch(error){return {isError:true,content:[{type:'text',text:error instanceof Error?error.message:String(error)}]}}
 })
 return mcp
}

export function createComputerService(){
 // 与 pi-web 相同的无会话 JSON 响应模式；Computer Use 无跨请求状态，无需持久连接。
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
    if(size>1024*1024){res.writeHead(413).end();return}
    input.push(part)
   }
   const payload=JSON.parse(Buffer.concat(input).toString('utf8'))
   const transport=new StreamableHTTPServerTransport({sessionIdGenerator:undefined,enableJsonResponse:true})
   const mcp=computerMcpServer(extra)
   res.once('close',()=>void mcp.close())
   await mcp.connect(transport)
   await transport.handleRequest(req,res,payload)
  }catch{
   if(!res.headersSent)res.writeHead(400)
   res.end()
  }
 })
 const extra=deskDive(server)
 return server
}
