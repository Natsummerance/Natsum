// A permission hook using Pi's public extension API; Pi still owns tool execution.
// DSH-style policy: the Natsum permission mode is the sandbox. Inside it, writes and
// commands run silently; outside it, the call is blocked with a reason the model can
// adapt to. No confirmation dialog unless the user opts in via NATSUM_APPROVAL_PROMPTS.
import {fileURLToPath} from 'node:url';
import {workspacePath} from '../native-runtime.mjs';

// 与 Pi resolveToCwd 保持一致，避免前端写入相对路径时误拒绝，也不能用
// @、文件 URL 或工作区目录中的软链绕过同一工作目录检查。
async function inside(root:string|undefined,path:string){
 const normalized=path.replace(/[\u00A0\u2000-\u200A\u202F\u205F\u3000]/g,' ').replace(/^@/,'');
 try{return await workspacePath(root,normalized.startsWith('file://')?fileURLToPath(normalized):normalized);}
 catch{return false;}
}
export default function(pi:any){
 const inputTag=process.env.NATSUM_PI_INPUT_TAG;
 // 原生 Pi 在 input 钩子之后才展开技能与模板。将跨内核可见历史单独
 // 记入原生会话，不增加模型轮次，也不能污染模板参数或遮住命令前缀。
 if(inputTag)pi.on('input',(event:any)=>{
  if(event.source!=='rpc'||!event.text.startsWith(inputTag))return;
  const {context,command}=JSON.parse(event.text.slice(inputTag.length));
  if(typeof context!=='string'||typeof command!=='string'||!command.startsWith('/'))return;
  pi.sendMessage({customType:'natsum-visible-context',content:context,display:false},{triggerTurn:false});
  return {action:'transform',text:command};
 });
 pi.on('tool_call',async(event:any)=>{
  const mode=process.env.NATSUM_PERMISSION??'read-only';
  // 联网工具已原生注册（pi-web 扩展），名称不再带 mcp__natsum_web__ 前缀。
  const readOnly=['read','grep','find','ls','web_search','web_fetch'].includes(event.toolName);
  if(readOnly)return;
  if(mode==='read-only')return {block:true,reason:'This Natsum session is read-only'};
  const prompts=process.env.NATSUM_APPROVAL_PROMPTS==='1';
  const root=process.env.NATSUM_WORKSPACE;
  const declared=[event.input?.path,event.input?.file_path,event.input?.filePath,event.input?.dir]
   .filter((value:any)=>typeof value==='string'&&value.trim().length>0) as string[];
  if(mode==='danger-full-access')return;
  // Acknowledging an individual operation cannot expand its workspace.
  for(const path of declared)if(!await inside(root,path))return {block:true,reason:'Outside the authorized Natsum workspace'};
  if(prompts){
   const summary=declared[0]??event.input?.command??event.toolName;
   const response=await fetch(new URL('/native/approval',process.env.NATSUM_OPENAI_BASE_URL),{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+process.env.NATSUM_OPENAI_API_KEY},body:JSON.stringify({id:event.toolCallId,name:event.toolName,summary,preview:JSON.stringify(event.input,null,2)})});
   if(!response.ok||!(await response.json()).allow)return {block:true,reason:'The user declined this tool call'};
   return;
  }
 });
}
