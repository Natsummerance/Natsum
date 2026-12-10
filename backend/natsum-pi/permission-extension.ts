// A permission hook using Pi's public extension API; Pi still owns tool execution.
// DSH-style policy: the Natsum permission mode is the sandbox. Inside it, writes and
// commands run silently; outside it, the call is blocked with a reason the model can
// adapt to. No confirmation dialog unless the user opts in via NATSUM_APPROVAL_PROMPTS.
export default function(pi:any){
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
  const inside=(path:string)=>{
   if(!root)return true;
   const base=root.endsWith('/')?root:root+'/';
   return path===root||path.startsWith(base);
  };
  if(mode==='danger-full-access')return;
  if(prompts){
   const response=await fetch(new URL('/native/approval',process.env.NATSUM_OPENAI_BASE_URL),{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+process.env.NATSUM_OPENAI_API_KEY},body:JSON.stringify({id:event.toolCallId,name:event.toolName,summary:event.toolName,preview:JSON.stringify(event.input,null,2)})});
   if(!response.ok||!(await response.json()).allow)return {block:true,reason:'The user declined this tool call'};
   return;
  }
  // workspace-write: silent inside the authorized workspace, blocked outside it.
  if(declared.length&&!declared.every(inside))return {block:true,reason:'Outside the authorized Natsum workspace'};
 });
}