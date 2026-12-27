// One DeskDive process per native computer endpoint. Keep the observation
// envelope and the stop/resume state across short-lived HTTP transports.
import {sdk} from '../natsum-mcp/sdk.mjs'
import {fileURLToPath} from 'node:url'
import {existsSync} from 'node:fs'
import {createHash} from 'node:crypto'
import {readFile} from 'node:fs/promises'
const embedded=fileURLToPath(new URL('./bin/deskdive',import.meta.url))
const command=existsSync(embedded)?embedded:fileURLToPath(new URL('../../../../toolchains/desktop/DeskDive/0.2.0/deskdive',import.meta.url))
const titles={desktop_observe:'观察桌面',desktop_act:'操作桌面',overlay_annotate:'屏幕标注',session_status:'查看控制状态',session_stop:'停止控制',session_resume:'恢复控制'}
export function deskDive(server){
 let pending
 async function connect(){
  if(createHash('sha256').update(await readFile(command)).digest('hex')!=='db7bdebd2dc8f3d8e48b12e1a4156d6658ee2161a676061db9d7d8b89a0fe563')throw Error('DeskDive 校验失败')
  const {Client}=sdk('client/index'),{StdioClientTransport}=sdk('client/stdio')
  const client=new Client({name:'natsum-desktop',version:'1.0.0'})
  try{
   await client.connect(new StdioClientTransport({command,args:['mcp'],stderr:'ignore'}),{timeout:5000})
   const {tools}=await client.listTools()
   const mapped=tools.filter(t=>Object.hasOwn(titles,t.name)).map(t=>({
    name:'deskdive_'+t.name,description:titles[t.name]+'。'+t.description,inputSchema:t.inputSchema,
    annotations:{title:'DeskDive · '+titles[t.name],readOnlyHint:['desktop_observe','session_status'].includes(t.name),destructiveHint:['desktop_act','session_resume'].includes(t.name),openWorldHint:true},
    execute:args=>client.callTool({name:t.name,arguments:args},undefined,{timeout:120000})
   }))
   client.onclose=()=>{pending=undefined}
   return {client,tools:mapped}
  }catch(e){await client.close().catch(()=>{});throw e}
 }
 server.once('close',()=>{pending?.then(v=>v.client.close()).catch(()=>{})})
 return async()=>{
  if(process.platform!=='darwin'||process.arch!=='arm64'||!existsSync(command))return []
  try{return (await (pending??=connect())).tools}
  catch(e){pending=undefined;console.error('DeskDive:',e.message);return []}
 }
}
