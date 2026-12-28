import {tool} from '../native-runtime.mjs';

// The SDK puts a child tool's owner on the message, not on the content
// block. Keep that owner even when a terminal block omits it. These are
// display fields only; the SDK's input and permission response stay intact.
function origin(message){
 return {
  ...(message.parent_tool_use_id?{parentToolUseId:message.parent_tool_use_id}:{}),
  ...(message.agent_id?{parentAgentId:message.agent_id}:{}),
 };
}

export class ClaudeToolCalls {
 #calls=new Map();
 get(id){return this.#calls.get(id);}
 observe(message,backgroundCalls){
  if(message.type!=='assistant'&&message.type!=='user')return;
  for(const block of message.message?.content??[]){
   if(message.type==='assistant'&&block.type==='tool_use'){
    const {id,input}=block,meta={input,...origin(message)};
    const name=block.name==='mcp__natsum_shell__powershell'?'PowerShell':block.name;
    this.#calls.set(id,{name,meta});
    tool(id,name,'running','',meta);
   }else if(message.type==='user'&&block.type==='tool_result'){
    const {tool_use_id:id,content}=block,call=this.#calls.get(id);
    this.#calls.delete(id);
    // 后台任务的 tool_result 只表示启动成功。唯一终态来自 task_notification。
    if(backgroundCalls?.delete(id))continue;
    const text=typeof content==='string'?content:
     Array.isArray(content)&&content.every(c=>c.type==='text')?content.map(c=>c.text).join('\n'):JSON.stringify(content);
    tool(id,call?.name??'native_tool',block.is_error?'failed':'succeeded',text,
     {...call?.meta,...origin(message)});
   }
  }
 }
}
