import {reduceWorkflowRunsState} from "../../shared/src/gloom-protocol-v4/workflow-runs-reducer.js";
import type {WorkflowRunsState} from "../../shared/src/gloom-protocol-v4/workflow-runs.js";
import type {WorkflowCausalityGraphData} from "../../ui/src/components/workflow-graph/types.js";
import type {GloomSavedWorkflowArgsDeclaration} from "@gloom/shared";
import {requestLocal,type LocalTurn} from "./natsum-chat.js";
import type {NatsumSelection} from "./natsum-model-service.js";

export type Step={id:string;label:string;prompt:string};
export type Meta={description:string;whenToUse?:string;args?:GloomSavedWorkflowArgsDeclaration};
export type Inspection={ok:boolean;digest?:string;script?:string;meta?:Meta;diagnostics:{line:number;column:number;message:string}[];
 graph?:WorkflowCausalityGraphData;operations?:string[];commands?:string[];askCount?:number;artifacts?:{id:string;kind:string}[];modelReferences?:{name:string}[]};
type Msg={role:"system"|"user"|"assistant";content:string};
export interface NatsumWorkflowChat{
 send(text:string,options?:undefined,workflow?:boolean):Promise<string>;stop():void;
 subscribe(listener:()=>void):()=>void;getSnapshot():{sessionId:string;turns:LocalTurn[];ready:boolean};
 beginWorkflowTurn(prompt:string,input:{messages:Msg[];model:string;provider:string;effort?:string;executor:string;workflowStep?:{runId:string;name:string;actor:string;stepId:string}}):Promise<LocalTurn>;
}
type Entry={name:string;source:string;meta?:Meta;updated:number};
export type FileItem={record:{id:string;kind:string;version:number;contentType?:string;sourcePath?:string;title?:string};text?:string;base64?:string};
export type Preset={id:string;kind:"chart"|"table"|"metrics"|"board";title?:string;spec?:unknown;items:{sequence:number;siteId:string;ordinal:number;item?:unknown}[]};
type Outcome={id:string;sessionId:string;status:string;started:number;ended?:number;graph?:WorkflowCausalityGraphData;
  runs?:WorkflowRunsState;name:string;result?:unknown;files:FileItem[];reports:unknown[];presets?:Preset[];actors:{name:string;id:string}[]};
type Data={steps:Step[];tab:"quick"|"library";name:string;source:string;argText:string;saved:Entry[];history:Outcome[]};
type EventFrame={runId:string;type:"engine_event";sequence:number;event:Record<string,unknown>&{type:string}}
  |{runId:string;type:"model_request";stepId:string;actorId?:string;prompt:string;requestId:string;sessionId:string;persona?:{name?:string;system?:string;model?:string}}
  |{runId:string;type:"settlement";settlement:{status:string;error?:unknown;artifact?:unknown}}
  |{runId:string;type:"artifact"}&FileItem|{runId:string;type:"model_cancel";requestId:string};
type Packet={inspection?:Inspection;events:EventFrame[];pending:boolean};
export const err=(e:unknown)=>e instanceof Error?e.message:String(e);
export const draftName=(name:string)=>/^[A-Za-z0-9_.-]{1,64}$/.test(name)&&!/^\.+$/.test(name);
export const example="/* gloom-workflow\ndescription: 两位角色分两阶段独立审阅，发布最终 Markdown\nwhenToUse: 需要起草和复核简短说明时\nargs:\n  topic:\n    type: string\n    default: \"项目说明\"\n*/\nartifact.table(\"actors\", { title: \"角色进度\", columns: [{ field: \"role\", label: \"角色\" }, { field: \"state\", label: \"进度\" }] });\nphase(\"起草\");\nconst writer = agent(\"起草\", \"Give a short first draft.\");\nconst reviewer = agent(\"复核\", \"Review the provided draft and return the edited text.\");\nconst draft = await writer.ask(\"Draft a short note about \" + String(args.topic));\nreport({ role: \"起草\", state: \"已提交草稿\" }, \"actors\");\nphase(\"复核\");\nconst result = await reviewer.ask(\"Review this draft: \" + draft);\nreport({ role: \"复核\", state: \"已完成\" }, \"actors\");\nawait artifact.markdown(\"review\", result, { title: \"复核结果\" });\nreturn result;\n";
export function download(name:string,content:BlobPart|Uint8Array,type="text/plain"){
 const link=document.createElement("a"),url=URL.createObjectURL(new Blob([content as BlobPart],{type}));
 link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
const repos=new WeakMap<NatsumWorkflowChat,Map<string,WorkflowStore>>();
const unit=():Step=>({id:crypto.randomUUID(),label:"步骤 1",prompt:""});
export async function engine(op:string,body:Record<string,unknown>):Promise<Packet>{
 const res=await requestLocal("workflow",{id:crypto.randomUUID(),op,...body},AbortSignal.timeout(18000));
 const json=await res.json();if(!res.ok||!Array.isArray(json?.value?.events))throw Error(json.error?.message||"工作流服务响应无效");
 return json.value;
}
export function repository(chat:NatsumWorkflowChat,scope:string){
 let group=repos.get(chat);if(!group){group=new Map();repos.set(chat,group);}
 let target=group.get(scope);if(!target){target=new WorkflowStore(chat,scope);group.set(scope,target);}return target;
}

let db:Promise<IDBDatabase>|undefined;
function database(){
 return db??=new Promise<IDBDatabase>((resolve,reject)=>{
  const request=indexedDB.open("natsum-workflow-v1",1);
  request.onupgradeneeded=()=>request.result.createObjectStore("workspaces");
  request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);
 });
}
async function stored(scope:string,value?:Data):Promise<Data|undefined>{
 const d=await database();
 return new Promise((res,rej)=>{
  const txn=d.transaction("workspaces",value?"readwrite":"readonly"),store=txn.objectStore("workspaces");
  const q=value?store.put(value,scope):store.get(scope);
  txn.oncomplete=()=>res(value?undefined:q.result);txn.onerror=()=>rej(txn.error);txn.onabort=()=>rej(txn.error);
 });
}

type Active={id:string;sessionId:string;owned?:string;stop:boolean;cancelWait?:()=>void;actors:Map<string,Msg[]>};
export class WorkflowStore{
 private chat:NatsumWorkflowChat;private scope:string; private observers=new Set<()=>void>();
 private active?:Active;private saveTimer?:ReturnType<typeof setTimeout>;private epoch=0;
 private val:{data:Data;inspection?:Inspection;ready:boolean;checking:boolean;busy:boolean;notice:string}={
 data:{steps:[unit()],tab:"quick",name:"review",source:example,argText:"{}",saved:[],history:[]},ready:false,checking:false,busy:false,notice:""};
 constructor(chat:NatsumWorkflowChat,scope:string){
  this.chat=chat;this.scope=scope;
  void stored(scope).then(data=>{
   if(data){for(const h of data.history)if(!h.ended){h.status="页面已中断，未重发模型请求";h.ended=Date.now();}this.val={...this.val,data};}
   this.patch({ready:true});if(data)this.persist();
  }).catch(()=>this.patch({ready:true,notice:"当前浏览器无法读取工作流库，重要定义请导出备份。"}));
  window.addEventListener("pagehide",()=>{if(this.saveTimer){clearTimeout(this.saveTimer);void this.flush();}if(this.active)this.stop();});
 }
 getSnapshot=()=>this.val;
 subscribe=(fn:()=>void)=>{this.observers.add(fn);return()=>{this.observers.delete(fn);};};
 private patch(p:Partial<typeof this.val>){this.val={...this.val,...p};for(const f of this.observers)f();}
 setData(p:Partial<Data>,save=true){this.patch({data:{...this.val.data,...p}});if(save)this.persist();}
 notice=(notice:string)=>this.patch({notice});
 private persist(){if(this.saveTimer)clearTimeout(this.saveTimer);this.saveTimer=setTimeout(()=>void this.flush(),180);}
 private async flush(){this.saveTimer=undefined;try{await stored(this.scope,this.val.data);return true;}catch{this.notice("工作流未保存到浏览器，请导出备份。");return false;}}
 change(source:string,name=this.val.data.name){this.epoch++;this.patch({inspection:undefined,checking:false,notice:""});this.setData({name,source});}
 async save(){const {name,source,saved}=this.val.data;if(!draftName(name)){this.notice("名称请使用 1–64 位英文、数字、下划线、连字符或点。");return;}
  if(!this.val.inspection?.ok){await this.inspect();if(!this.val.inspection?.ok)return;}
  if(source!==this.val.data.source||name!==this.val.data.name)return;
  this.setData({saved:[{name,source,meta:this.val.inspection.meta,updated:Date.now()},...saved.filter(s=>s.name!==name)]},false);
  if(await this.flush())this.notice("已保存当前工作区的定义");}
 async remove(name:string){this.setData({saved:this.val.data.saved.filter(s=>s.name!==name)},false);await this.flush();}
 async inspect(){const generation=++this.epoch;this.patch({checking:true,notice:""});
  try{const result=await engine("inspect",{definition:this.val.data.source});if(generation===this.epoch)this.patch({inspection:result.inspection});return result.inspection;}
  catch(e){if(generation===this.epoch)this.notice(err(e));return undefined;}finally{if(generation===this.epoch)this.patch({checking:false});}}
 private outcome(id:string,p:Partial<Outcome>){this.setData({history:this.val.data.history.map(s=>s.id===id?{...s,...p}:s)});}
 private get(id:string){return this.val.data.history.find(h=>h.id===id)!;}
 private stopOwned(a:Active){
  const v=this.chat.getSnapshot(),last=v.turns.at(-1);
  if(a.owned&&v.sessionId===a.sessionId&&last?.id===a.owned&&last.state==="running")this.chat.stop();
 }
 stop(){
  const a=this.active;if(!a||a.stop)return;a.stop=true;this.stopOwned(a);a.cancelWait?.();
  this.outcome(a.id,{status:"已请求停止"});void engine("cancel",{runId:a.id}).then(p=>{
   const done=p.events.find(v=>v.type==="settlement");this.outcome(a.id,{status:done?.type==="settlement"?"工作流已停止":"停止请求已发送，状态待确认",ended:Date.now()});
  }).catch(()=>this.outcome(a.id,{status:"停止状态未确认",ended:Date.now()}));
 }
 private async model(a:Active,item:Extract<EventFrame,{type:"model_request"}>,selection:NatsumSelection,executor:string){
  if(this.chat.getSnapshot().sessionId!==a.sessionId||a.stop)throw Error("会话已切换或已停止");
  const before=new Set(this.chat.getSnapshot().turns.map(t=>t.id)),actor=item.actorId;
  let pending:Promise<LocalTurn>;
  if(actor){
    const persona=item.persona||{};
    const requested=persona.model;
    // 模型 ID 可以含斜杠，仅剥离已知供应商前缀，避免把 DeekSuck 角色发往本机服务。
    const provider=[selection.provider,"oMLX","DeekSuck"].find(id=>requested?.startsWith(id+"/")) ?? selection.provider;
    const model=requested?.startsWith(provider+"/") ? requested.slice(provider.length+1) : requested || selection.id;
    const history=a.actors.get(actor)??(persona.system?[{role:"system" as const,content:persona.system}]:[]);
    const messages:Msg[]=[...history,{role:"user",content:item.prompt}];
    pending=this.chat.beginWorkflowTurn(item.prompt,{messages,model,provider,effort:selection.effort,executor,workflowStep:{runId:a.id,name:this.get(a.id).name,actor:persona.name||actor,stepId:item.stepId}}).then(turn=>{
      if(turn.state==="completedSuccess")a.actors.set(actor,[...messages,{role:"assistant",content:turn.answer}]);
      return turn;});
  }else{
    if(await this.chat.send(item.prompt,undefined,true)!=="sent")throw Error("本机会话未接纳工作流步骤");
    pending=new Promise((resolve,reject)=>{let unsub=()=>{};const check=()=>{
      const v=this.chat.getSnapshot(),t=v.turns.find(x=>!before.has(x.id)&&x.text===item.prompt);
      if(v.sessionId!==a.sessionId||a.stop||!t){unsub();reject(Error("工作流轮次已中断"));return;}
      if(t.state!=="running"){unsub();resolve(t);}
    };unsub=this.chat.subscribe(check);a.cancelWait=()=>{unsub();reject(Error("已停止"));};check();});
  }
  const own=this.chat.getSnapshot().turns.find(t=>!before.has(t.id)&&t.text===item.prompt);
  a.owned=own?.id;if(a.stop)this.stopOwned(a);const turn=await pending;
  if(a.owned!==turn.id)throw Error("工作流步骤响应归属不符");a.owned=undefined;a.cancelWait=undefined;
  if(turn.state!=="completedSuccess")throw Error(turn.error||"模型步骤未完成");return turn.answer;
 }
 async start(quick:boolean,selection:NatsumSelection|null,executor:string,allowWorkspace:boolean,allowCommands=false){
  if(this.active||!this.val.ready)return;
  const view=this.chat.getSnapshot(),d=this.val.data;
  const inspected=this.val.inspection;
  if(!quick&&(!inspected?.ok||!inspected.digest))return;
  if(!quick && inspected?.askCount===0 && !selection)selection={id:"",provider:"oMLX"};
  if(!selection||((quick||inspected?.askCount)&&!view.ready)){this.notice("先选择已驻留的本机模型，等待当前会话空闲。");return;}
  let args:unknown={};if(!quick){try{args=JSON.parse(d.argText);}catch{this.notice("运行参数不是有效 JSON");return;}}
  const a:Active={id:crypto.randomUUID(),sessionId:view.sessionId,actors:new Map(),stop:false};
  this.active=a;const outcome:Outcome={id:a.id,sessionId:a.sessionId,started:Date.now(),name:quick?"顺序工作流":d.name,
    status:"运行中",files:[],reports:[],actors:[],graph:quick?quickGraph(d.steps):inspected?.graph};
  this.setData({history:[outcome,...d.history].slice(0,24)});this.patch({busy:true,notice:""});
  try{
   let packet=await engine("start",{runId:a.id,sessionId:a.sessionId,...(quick?{templateId:"sequential-v1",steps:d.steps}:
      {templateId:"gloom-dwf-v1",definition:d.source,digest:inspected?.digest,arguments:args,allowWorkspace,allowCommands})});
   while(!a.stop){
    let request:Extract<EventFrame,{type:"model_request"}>|undefined;
    for(const f of packet.events){
     if(f.runId!==a.id)throw Error("工作流事件归属不符");
     const row=this.get(a.id);
     if(f.type==="engine_event"){const {type,...payload}=f.event;
       const runs=reduceWorkflowRunsState(row.runs,{runId:a.id,sequence:f.sequence,eventType:type,payload})??row.runs;
       let presets=row.presets??[];
       if(type==="artifact-published"){
        const artifact=payload.artifact as Partial<Preset>|undefined;
        if(artifact?.id&&artifact.kind&&["chart","table","metrics","board"].includes(artifact.kind)&&!presets.some(p=>p.id===artifact.id))
         presets=[...presets,{id:artifact.id,kind:artifact.kind,title:artifact.title,spec:artifact.spec,items:[]}];
       }else if(type==="report"&&typeof payload.artifactId==="string"){
        const ref=payload.instance as {siteId:string;ordinal:number};
        presets=presets.map(p=>p.id===payload.artifactId?{...p,items:[...p.items,{sequence:f.sequence,siteId:ref.siteId,ordinal:ref.ordinal,item:payload.item}]}:p);
       }
       this.outcome(a.id,{runs,presets,...(type==="report"?{reports:[...row.reports,payload.item].slice(-150)}:{})});
     }else if(f.type==="artifact"){this.outcome(a.id,{files:[...row.files,f]});}
     else if(f.type==="model_request"){if(request)throw Error("并发超过当前会话容量");request=f;}
     else if(f.type==="settlement"){
      const state=f.settlement;this.outcome(a.id,{status:state.status==="completed"?(quick?"顺序工作流已完成":"工作流已完成"):
       state.status==="stopped"?"工作流已停止":"工作流失败 · "+JSON.stringify(state.error),ended:Date.now(),result:state.artifact});return;}
    }
    if(request){const actor=request.persona?.name||request.stepId;
     this.outcome(a.id,{status:"正在执行 "+actor,actors:[...this.get(a.id).actors,{name:actor,id:request.requestId}]});
     let answer:string;
     try{answer=await this.model(a,request,selection,executor);}
     catch(e){if(a.stop)return;packet=await engine("reject",{runId:a.id,requestId:request.requestId,error:err(e)});continue;}
     if(a.stop)return;
     packet=await engine("resolve",{runId:a.id,requestId:request.requestId,result:{text:answer}});continue;}
    if(!packet.pending)throw Error("工作流结束但未返回结算事件");
    packet=await engine("poll",{runId:a.id});
   }
  }catch(e){if(!a.stop){this.outcome(a.id,{status:"工作流状态未确认 · "+err(e),ended:Date.now()});this.stopOwned(a);void engine("cancel",{runId:a.id}).catch(()=>{});}}
  finally{if(this.active===a)this.active=undefined;this.patch({busy:false});void this.flush();}
 }
}
function quickGraph(steps: readonly Step[]): WorkflowCausalityGraphData {
  const phases = steps.map((step, i) => ({ id: `phase#${i + 1}`, name: `步骤 ${i + 1}` }));
  return {
    steps: steps.map((step, i) => ({ id: `ask#${i + 1}`, kind: "ask" as const,
      label: step.label, lane: "actor#1", phase: `phase#${i + 1}` })),
    lanes: [{ id: "actor#1", name: "Natsum 单模型" }],
    participants: steps.map((step, i) => ({ id: `phase#${i + 1}:actor#1`, phase: `phase#${i + 1}`,
      lane: "actor#1", steps: [`ask#${i + 1}`] })),
    handoffs: [], phases,
    phaseEdges: phases.slice(1).map((phase, i) => ({ from: phases[i]!.id, to: phase.id })),
    exits: phases.length ? [phases[phases.length - 1]!.id] : [],
  };
}


