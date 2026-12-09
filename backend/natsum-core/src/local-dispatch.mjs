// Adapt the original Gloom scheduler's dispatch requests to Natsum's seven-kernel API.
import {randomUUID} from "node:crypto";
const origin=process.env.NATSUM_LOCAL_ORIGIN;
export const runtimeState={pending:new Map(),activeJobs:0,historyRevision:0};
export async function localCall(name,body){
 if(!origin)throw Error("Natsum execution service is unavailable");
 const response=await fetch(origin+"/natsum-files/v1/natsum/"+name,{method:"POST",headers:{"Content-Type":"application/json","Origin":origin,"X-Natsum-Intent":"1"},body:JSON.stringify(body)});
 if(!response.ok){const data=await response.json();throw Error(data.error?.message || "Local request failed");}
 return response;
}
async function value(name,body){return(await(await localCall(name,body)).json()).value;}
export async function dispatchScheduled(request){
 const sessionId=request.targetTaskId || randomUUID(),id=randomUUID(),started=Date.now();
 const tools=new Map();
 const turn={id,text:request.prompt,answer:"",reasoning:"",model:"",provider:"oMLX",requestedExecutor:"auto",tools:[],started,state:"failed"};
 runtimeState.activeJobs++;
 try{
  const {models}=await value("models",{}),selection=request.modelSelection || {};
  const selectedId=selection.modelId || selection.model;
  const model=selectedId ? models.find(m=>m.id===selectedId && (!selection.providerId || m.provider===selection.providerId)) : models.find(m=>m.loaded && (!m.efforts.length || m.defaultEffort));
  if(!model || !model.loaded)throw Error("请先选择已经驻留的本机模型及有效思考档位");
  turn.model=model.id;
  let mode=await value("modes",{op:"get",sessionId});
  if(request.mode==="plan")mode=await value("modes",{op:"plan",sessionId,active:true});
  const loaded=await value("history",{op:"load",sessionId}).catch(()=>({turns:[]}));
  const prior=loaded.turns || [];
  const messages=prior.flatMap(t=>[{role:"user",content:t.text},{role:"assistant",content:t.answer}]);
  messages.push({role:"user",content:request.prompt});
  const wanted=selection.options?.reasoningLevel || selection.thoughtLevel || selection.reasoningEffort;
  if(wanted && !model.efforts.includes(wanted))throw Error("自动化所选思考档位已不在模型目录中，请修改任务设置");
  const effort=wanted || model.defaultEffort;
  if(model.efforts.length && !effort)throw Error("请在自动化的模型选择中设置思考档位");
  if(effort)turn.effort=effort;
  const response=await localCall("chat",{requestId:id,sessionId,modeRevision:mode.revision,executor:"auto",provider:model.provider,model:model.id,...(effort?{effort}:{}),messages});
  turn.executor=response.headers.get("X-Natsum-Executor") || undefined;
  let buffer="",done=false;
  const decoder=new TextDecoder();
  for await(const bytes of response.body){
   buffer+=decoder.decode(bytes,{stream:true});
   let end;
   while((end=buffer.indexOf("\n"))>=0){
    const line=buffer.slice(0,end);buffer=buffer.slice(end+1);if(!line.trim())continue;
    const frame=JSON.parse(line);
    if(frame.kind==="text"){turn.answer+=frame.text;if(!turn.firstToken)turn.firstToken=Date.now();}
    if(frame.kind==="reasoning")turn.reasoning+=frame.text;
    if(frame.kind==="usage")turn.usage=frame.usage;
    if(frame.kind==="tool")tools.set(frame.id,frame);
    if(frame.kind==="approval")runtimeState.pending.set(frame.id,frame);
    if(frame.kind==="approval_end")runtimeState.pending.delete(frame.id);
    if(frame.kind==="error")throw Error(frame.message);
    if(frame.kind==="done")done=true;
   }
  }
  if(!done || !turn.answer.trim())throw Error("后台内核未完整结束");
  turn.state="completedSuccess";
  turn.ended=Date.now();turn.tools=[...tools.values()];
  await value("history",{op:"append",sessionId,expectedTurnCount:prior.length,turn});
  runtimeState.historyRevision++;
  return {taskId:sessionId,sessionId};
 }finally{
  for(const [key,row] of runtimeState.pending)if(row.requestId===id)runtimeState.pending.delete(key);
  runtimeState.activeJobs--;
 }
}

