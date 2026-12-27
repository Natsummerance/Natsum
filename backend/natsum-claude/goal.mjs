// SDK 的 getSessionMessages 不返回 attachment，把 /goal 作为新输入则会给会话
// 添加查询消息。只投影本 actor 的 SessionStart 路径下原生 goal_status 标记。
import {open,realpath} from 'node:fs/promises';
import {basename,join,relative,isAbsolute,sep} from 'node:path';
import {constants} from 'node:fs';
export function claudeGoal(runtime){
 let transcript,position=0,source,goal=null,lastGoal=null,anchor,accepted,serial=Promise.resolve();
 function observe(message,turn){
  if(!turn?.objective||message.type!=='command_lifecycle'||message.command_uuid!==turn.uuid)return;
  if(message.state==='started'){
   const time=Date.parse(message.written_at);
   accepted={threadId:message.session_id,id:turn.uuid,objective:turn.objective,status:'active',createdAt:time,updatedAt:time};
  }
  if(message.state==='cancelled'||message.state==='failed')accepted=undefined;
 }
 function snapshot(threadId){
  if(accepted?.threadId===threadId&&accepted.id!==goal?.id)return {goal:accepted};
  return {goal,...(lastGoal?{lastGoal}:{})};
 }
 const capture=async input=>{
  if(!input.agent_id&&input.transcript_path)transcript=input.transcript_path;
  return {};
 };
 async function read(threadId){
  if(!threadId||!/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(threadId))throw Error('Claude 会话尚未就绪');
  const root=join(await realpath(runtime.profile),'projects'),filename=threadId+'.jsonl';
  // 初始化后、首次输入前，SDK 可能尚未触发 SessionStart。
  const fallback=join(root,(await realpath(runtime.workspace)).replace(/[^a-zA-Z0-9]/g,'-'),filename);
  let path;
  try{path=await realpath(transcript&&basename(transcript)===filename?transcript:fallback);}
  catch(error){if(error.code==='ENOENT')return {goal:accepted?.threadId===threadId?accepted:null};throw error;}
  const rel=relative(root,path);
  if(isAbsolute(rel)||rel.split(sep).length!==2||rel.startsWith('..'+sep)||basename(path)!==filename)
   throw Error('Claude 目标不属于当前会话');
  const file=await open(path,constants.O_RDONLY|constants.O_NOFOLLOW);
  try{
   const {size,ino}=await file.stat();
   if(source!==ino||size<position){source=ino;position=0;goal=lastGoal=null;anchor=undefined;}
   if(size===position)return snapshot(threadId);
   // 固定本次读取的末尾，未完整落盘的最后一条留到下次查询。
   const stream=file.createReadStream({start:position,end:size-1,autoClose:false,encoding:'utf8'});
   let fragment='';
   for await(const chunk of stream){
    const lines=(fragment+chunk).split('\n');fragment=lines.pop();
    for(const line of lines){
     if(!line.includes('"goal_status"')&&!(anchor&&line.includes(anchor)))continue;
     let row;try{row=JSON.parse(line);}catch{continue;}
     if(row.sessionId!==threadId||row.isSidechain)continue;
     // 紧随 sentinel 的 user.uuid 就是 SDK command_uuid，冷重启仍能
     // 保留启动确认时的目标标识，无须另建目标数据库。
     if(anchor&&goal&&row.type==='user'&&row.parentUuid===anchor){
      goal.id=row.uuid;anchor=undefined;
      if(accepted?.id===goal.id)accepted=undefined;
      continue;
     }
     const marker=row.attachment;
     if(row.type!=='attachment'||marker?.type!=='goal_status'||!marker.condition||typeof marker.met!=='boolean')continue;
     lastGoal=null;
     if(marker.sentinel&&marker.met){goal=null;anchor=undefined;continue;}
     if(marker.sentinel||goal?.objective!==marker.condition){
      goal={threadId,id:row.uuid,objective:marker.condition,status:'active',createdAt:Date.parse(row.timestamp)};
      anchor=marker.sentinel?row.uuid:undefined;
     }
     if(marker.reason)goal.reason=marker.reason;
     goal.updatedAt=Date.parse(row.timestamp);
     if(marker.met||marker.failed){
      lastGoal={...goal,status:marker.met?'complete':'failed',iterations:marker.iterations,
       timeUsedSeconds:Math.ceil(marker.durationMs/1000),tokensUsed:marker.tokens};
      if(accepted?.id===goal.id)accepted=undefined;
      goal=null;anchor=undefined;
     }
    }
   }
   position=size-Buffer.byteLength(fragment);
   return snapshot(threadId);
  }finally{await file.close();}
 }
 return {capture,observe,show(threadId){
  const task=serial.then(()=>read(threadId));
  serial=task.catch(()=>{});
  return task;
 }};
}
