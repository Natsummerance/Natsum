// A permission hook using Pi's public extension API; Pi still owns tool execution.
export default function(pi:any){
 pi.on('tool_call',async(event:any)=>{
  const mode=process.env.NATSUM_PERMISSION??'read-only';
  if(mode==='danger-full-access')return;
  const readOnly=['read','grep','find','ls'].includes(event.toolName);
  if(readOnly)return;
  if(mode==='read-only')return {block:true,reason:'This Natsum session is read-only'};
  const response=await fetch(new URL('/native/approval',process.env.NATSUM_OPENAI_BASE_URL),{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+process.env.NATSUM_OPENAI_API_KEY},body:JSON.stringify({id:event.toolCallId,name:event.toolName,summary:event.toolName,preview:JSON.stringify(event.input,null,2)})});
  if(!response.ok||!(await response.json()).allow)return {block:true,reason:'The user declined this tool call'};
 });
}
