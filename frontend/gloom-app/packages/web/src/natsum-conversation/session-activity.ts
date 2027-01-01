import type { LocalConversation, LocalSnapshot } from "../../../ui/src/v4/NatsumConversation.js";
import type {RunSnapshot,Session} from "./contract.js";
import type {createModes} from "../natsum-modes.js";
import type {createNatsumModelService} from "../natsum-model-service.js";
import type {WorkspaceInfo} from "../natsum-files.js";
import {effectiveExecutor,hasSessionFeature} from "../natsum-capabilities.js";
import {localValue} from "../natsum-workspace.js";

type Host={
  readonly current:Session;readonly executor:string;readonly disposed:boolean;notice:string;
  readonly generation:number;readonly selectedFile?:string;readonly ready:boolean;readonly busy:boolean;
  saved:ReadonlyMap<string,unknown>;info:WorkspaceInfo;
  models:ReturnType<typeof createNatsumModelService>;modes:ReturnType<typeof createModes>;
  pluginEnabled(name:string):boolean;
  publish():void;restoreServerRuns():Promise<void>;
};

export function sessionActivity(host:Host) {
  const {models,modes,info,saved,publish,restoreServerRuns}=host;
  type Activity = NonNullable<LocalSnapshot["activity"]>&{goalOwner?:string};
  type Goal = NonNullable<ReturnType<typeof modes.adapter.getSnapshot>["goal"]> & {
    roundsStarted?: number; timeUsedSeconds?: number;
  };
  const dshGoals = new Map<string,Goal|null>();
  const threadGoals = new Map<string,Goal|null>();
  const isThreadKernel=(name:string)=>["zcode","codex","claude","opencode"].includes(name);
  let activity: Activity | undefined;
  const automatic=()=>host.executor==="auto"||host.executor==="model";
  function goalKernel(){
    const run=host.current.turns.at(-1);
    const owner=run?.inputKind==="sendGoalCommand" && run.state==="running" ? run.executor :
      activity?.sessionId===host.current.id?activity.goalOwner:undefined;
    return automatic() && owner && (owner==="dsh"||isThreadKernel(owner)) ? owner : host.executor;
  }
  const ownsGoal=()=>goalKernel()==="dsh"||isThreadKernel(goalKernel());
  let progressTicket = 0;
  let goalBusy = false;
  let pendingGoal:{sid:string;commandId:string;confirm:()=>void}|undefined;
  function confirmGoalReceipt(sid:string,state:RunSnapshot){
    const pending=pendingGoal;
    if(!pending||pending.sid!==sid)return;
    const id=pending.commandId;
    if(state.runs.some(r=>r.sessionId===sid && r.inputKind==="sendGoalCommand" &&
      (r.sourceCommandId===id||r.requestId===id)) ||
      state.queue?.items.some(i=>i.kind==="sendGoalCommand"&&i.sourceCommandId===id))pending.confirm();
  }
  const waiting = new Set<string>();
  // Dumps shows the new label before its save returns. Keep Enter bound to
  // that exact draft. Never dispatch under an older or a different grant.
  function beforeSend(): Promise<boolean>|undefined {
    const {current:{id},executor,generation,selectedFile}=host;
    if(waiting.has(id))return Promise.resolve(false);
    const permission=modes.permissionWrite(id);
    // A peer may have started planning after we switched to Pi.
    const leavePlan=!host.busy&&modes.adapter.getSnapshot().plan?.active&&!modes.canPlan();
    if(!permission&&!leavePlan)return;
    const selected=models.getSelection();
    if(host.busy||!selected)return Promise.resolve(false);
    waiting.add(id);
    const saved=permission??modes.exitPlanReadOnly(id);
    return saved.then(error=>{
      if(host.disposed||id!==host.current.id||generation!==host.generation)return false;
      const now=models.getSelection();
      if(!error&&host.ready&&!host.busy&&executor===host.executor&&selectedFile===host.selectedFile&&
        selected.provider===now?.provider&&selected.id===now.id&&selected.effort===now.effort)return true;
      host.notice=error??"会话设置已更改，请确认后再发送";
      publish();
      return false;
    }).finally(()=>waiting.delete(id));
  }
  async function refreshActivity(force=false) {
    const owner=host.current, ticket=++progressTicket;
    // The optimistic first turn only has requestedExecutor. Wait for the
    // kernel acknowledgement before looking up a new session in the journal.
    if (!info.runsEnabled || (!force && !saved.has(owner.id) && !owner.turns.some(turn=>turn.executor))) return;
    try {
      const next = await localValue<Activity>("runs",{op:"activity",sessionId:owner.id});
      if (host.disposed || host.current!==owner || ticket!==progressTicket || next?.sessionId!==owner.id) return;
      const goal=dshGoals.get(owner.id);
      // 原生驱动可能在两次浏览器轮询之间结算，终态以持久事件为准。
      if(goal && next.nativeGoal?.targetId===goal.id && next.nativeGoal.status!=="active" && goal.phase==="active"){
        dshGoals.delete(owner.id);
      }
      activity=next;
      publish();
      if(next.goalOwner===goalKernel())refreshGoal();
    } catch (error) {
      if(!host.disposed && host.current===owner && ticket===progressTicket)console.warn("[natsum-activity]",error);
    }
  }
  const feature=(name:string)=>host.pluginEnabled(name)&&hasSessionFeature(info,effectiveExecutor(host.executor,host.current.turns.at(-1)),
    modes.adapter.getSnapshot().preset??"standard",name);
  async function dshGoal(action:string, objective?:string, silent=false) {
    const selection=models.getSelection();
    if(!selection)throw Error("请先选择模型");
    const sid=host.current.id,observed=dshGoals.get(sid);
    const params={sessionId:sid,selection:{modelId:selection.id,providerId:selection.provider,
      ...(selection.effort?{options:{reasoningLevel:selection.effort}}:{})}};
    const remote=<T>(method:string,fields:object={})=>localValue<T>("gloom",{
      service:"nativeRemote",executor:"dsh",method,args:[{...params,...fields}],
    });
    const {nativeSessionId:agentId}=await remote<{nativeSessionId:string}>("describe");
    if(!agentId || host.current.id!==sid)throw Error("会话已切换");
    async function invoke<T>(method:string,args:object={}) {
      const reply=await remote<{ok:boolean;value:T;error?:{message?:string}}>("invoke",{
        namespace:"goals",method,args:{agentId,...args},
      });
      if(!reply.ok)throw Error(reply.error?.message||"原生目标操作未完成");
      return reply.value;
    }
    let goal=await invoke<Goal|null>("get");
    if(action!=="show"){
      if(action==="create" && goal)throw Error("已有目标，请用 /goal edit 修改或 /goal clear 清除");
      if(action!=="create" && !goal)throw Error("当前会话没有目标");
      if(goal && observed && (goal.id!==observed.id || goal.revision!==observed.revision)){
        dshGoals.set(sid,goal);
        throw Error("目标已更新，请再次确认");
      }
      if(host.current.id!==sid)throw Error("会话已切换");
      await invoke(action,{...(goal?{ref:{id:goal.id,revision:goal.revision}}:{}),
        ...(objective?{request:{objective}}:{})});
      goal=await invoke<Goal|null>("get");
    }
    if(silent&&(host.disposed||host.current.id!==sid||goalKernel()!=="dsh"||dshGoals.get(sid)!==observed))return;
    dshGoals.set(sid,goal);
    if(host.current.id!==sid)return;
    if(silent)publish();
    else if(action==="show")host.notice=goal?.objective??"当前会话未设置目标";
    if(action==="create" || action==="resume")void restoreServerRuns();
  }
  async function threadGoal(action:string,objective?:string,silent=false){
    const selection=models.getSelection();
    if(!selection)throw Error("请先选择模型");
    const kernel=goalKernel(),sid=host.current.id,key=kernel+":"+sid,seen=threadGoals.get(key);
    const read=action==="show";
    const response=await localValue<{startedTurn:boolean;snapshot:{
      runtime:{stateRevision:number};projection:{target?:{
        targetId:string;objective:string;status:string;iteration?:number;rounds?:number;timeUsedSeconds?:number;
      }|null;lastTarget?:{objective:string;status:string;reason?:string}};
    }}>("gloom",{
      service:"agent",executor:kernel,method:"goalSession",args:[{
        sessionId:sid,selection:{modelId:selection.id,providerId:selection.provider,
          ...(selection.effort?{options:{reasoningLevel:selection.effort}}:{})},
        inputId:crypto.randomUUID(),action:action==="create"?"set":action==="edit"?"replace":action,
        ...(!read&&action!=="create"&&seen?{expectedTargetId:seen.id}:{}),
        ...(objective?{objective}:{}),
      }],
    });
    if(host.disposed||host.current.id!==sid||goalKernel()!==kernel)return;
    if(silent && threadGoals.get(key)!==seen)return;
    const target=response.snapshot.projection.target;
    threadGoals.set(key,target?{id:target.targetId,objective:target.objective,revision:response.snapshot.runtime.stateRevision,
      roundsStarted:typeof target.rounds==="number"?target.rounds:target.iteration,
      timeUsedSeconds:target.timeUsedSeconds,
      phase:["complete","verified","completed"].includes(target.status)?"complete":target.status==="active"?"active":
        target.status==="paused"?"paused":"blocked",maxGoalRounds:0}:null);
    if(read&&!silent){
      const last=response.snapshot.projection.lastTarget;
      host.notice=target?.objective??(last?(last.status==="complete"?"已完成":"已停止")+" · "+last.objective:"当前会话未设置目标");
    }
    if(response.startedTurn)void restoreServerRuns();
    if(silent)publish();
  }
  const readingGoals=new Set<string>();
  function refreshGoal(){
    const kernel=goalKernel();
    if(host.disposed||!ownsGoal()||goalBusy||!models.canSend()||!feature("goals"))return;
    const key=kernel+":"+host.current.id;
    if(readingGoals.has(key))return;
    // Do not prewarm unrelated kernels just to populate hidden controls.
    const known=kernel==="dsh"?dshGoals.get(host.current.id):threadGoals.get(key);
    if(!known&&(activity?.sessionId!==host.current.id||activity.goalOwner!==kernel))return;
    readingGoals.add(key);
    const read=kernel==="dsh"?dshGoal("show",undefined,true):threadGoal("show",undefined,true);
    void read.catch(error=>{
      if(error?.code!=="goal_missing")console.warn("[natsum-goal]",error?.code??"unavailable");
    }).finally(()=>readingGoals.delete(key));
  }
  // Busy and held goals stay typed queue items until their kernel admits them.
  async function submitGoal(objective:string, options?:Parameters<LocalConversation["send"]>[1]) {
    const selection=models.getSelection(),sid=host.current.id;
    if(!selection||goalBusy)return "blocked" as const;
    goalBusy=true;
    try {
      if(!feature("goals"))throw Error("此内核或预设不支持会话目标");
      if(modes.adapter.getSnapshot().plan?.active)throw Error("请先退出计划模式");
      const modelSelection={providerId:selection.provider,modelId:selection.id,
        ...(selection.effort?{options:{reasoningLevel:selection.effort}}:{})};
      type Receipt={status:string;reasonCode?:string;message?:string};
      const commandId=crypto.randomUUID();
      const recorded=new Promise<Receipt>(resolve=>{
        pendingGoal={sid,commandId,confirm:()=>resolve({status:"accepted"})};
      });
      // A cold kernel can publish the run well before the command reply.
      // The existing run watcher is authoritative too. Never replay a POST.
      const submitted=localValue<Receipt>("gloom",{
        service:"agent",method:"sendConversationCommandV4",executor:host.executor,
        args:[{sessionId:sid,localRow:true,workspacePath:info.root,envelope:{
          sessionId:sid,type:"sendGoalCommand",clientId:"natsum-ui",commandId,issuedAt:Date.now(),
          payload:{text:objective,modelSelection,heldQueueDisposition:options?.heldQueueDisposition,
            expectedHeldQueueItemIds:options?.expectedHeldQueueItemIds},
        }}],
      }).catch(async error=>{
        if(!host.disposed && host.current.id===sid && (error?.name==="TimeoutError"||error instanceof TypeError)){
          await restoreServerRuns();
          throw Error("尚未确认目标，请查看当前会话");
        }
        throw error;
      });
      const ack=await Promise.race([recorded,submitted]);
      if(!["accepted","duplicate"].includes(ack.status)){
        throw Object.assign(Error(ack.message??"当前目标未被接收"),{code:ack.reasonCode});
      }
      if(host.current.id===sid){
        host.notice="";
        // The typed command is committed. Secondary reads must not block the
        // composer or turn a successful send into a failed, retryable input.
        void Promise.allSettled([modes.refresh(sid),restoreServerRuns()]).then(()=>{
          if(!host.disposed&&host.current.id===sid)void refreshActivity(true);
        });
      }
      return "sent" as const;
    }catch(error){
      if(host.current.id===sid){
        if(["guard.heldQueueConfirmationStale","heldQueueDispositionRequired"].includes((error as {code:string}).code)){
          await restoreServerRuns();
          return "confirmationRequired" as const;
        }
        host.notice=error instanceof Error?error.message:"目标操作失败";
      }
      return "blocked" as const;
    }finally{
      pendingGoal=undefined;
      goalBusy=false;
      if(!host.disposed&&host.current.id===sid){publish();refreshGoal();}
    }
  }
  async function goalAction(action:string,objective?:string){
    if(goalBusy)return false;
    goalBusy=true;
    const state=modes.adapter.getSnapshot(), sid=host.current.id;
    try {
      if(automatic() && action!=="create")await refreshActivity(true);
      if(host.disposed||host.current.id!==sid)throw Error("会话已切换");
      const kernel=goalKernel();
      if(kernel==="claude"&&["pause","resume"].includes(action))throw Error("Claude Code 不支持暂停或继续目标");
      if(!feature("goals"))throw Error("此内核或预设不支持会话目标");
      if(state.plan?.active && ["create","resume","edit"].includes(action))throw Error("请先退出计划模式");
      host.notice="";
      if(kernel==="dsh"){
        await dshGoal(action,objective);
      }else if(isThreadKernel(kernel)){
        await threadGoal(action,objective);
      }else if(action==="show"){
        host.notice=state.goal?.objective??"当前会话未设置目标";
      }else{
        const ref=state.goal?{id:state.goal.id,revision:state.goal.revision}:undefined;
        const error=await modes.change(action,{...(ref && action!=="create"?{ref}:{}),...(objective?{objective}:{})},sid);
        if(error)throw Error(error);
      }
      return host.current.id===sid;
    }catch(error){
      if(host.current.id===sid)host.notice=error instanceof Error?error.message:"目标操作失败";
      return false;
    }finally{goalBusy=false;publish();}
  }
  async function exportSession(markdown:boolean){
    const sessionId=host.current.id,selection=models.getSelection();
    if(!selection||host.executor!=="dsh"||!host.current.turns.length)throw Error("请先打开已有 DSH 会话");
    const {nativeSessionId}=await localValue<{nativeSessionId:string}>("gloom",{
      service:"nativeRemote",executor:"dsh",method:"describe",args:[{sessionId,selection:{
        modelId:selection.id,providerId:selection.provider,...(selection.effort?{options:{reasoningLevel:selection.effort}}:{})
      }}],
    });
    if(!nativeSessionId||host.current.id!==sessionId||host.executor!=="dsh")throw Error("会话已切换");
    const {exportDumpsSession}=await import("../natsum-dumps-remote.js");
    await exportDumpsSession(info.root,sessionId,nativeSessionId,markdown);
  }
  function activityView(){
    const {current}=host,executor=goalKernel();
    const base=modes.adapter.getSnapshot();
    const visible=activity?.sessionId===current.id?activity:undefined;
    const goal=executor==="dsh"?dshGoals.get(current.id):threadGoals.get(executor+":"+current.id);
    const tail=current.turns.at(-1);
    const run=tail?.state==="running"?tail:undefined;
    const supported=run?.planActive===true||feature("planMode");
    // 计划审批可能已在另一个窗口完成。较早的回合不能把计划切回来。
    // 已启动的进程仍受该次授权限制，不能把下轮恢复的授权显示成当前权限。
    const active=typeof run?.planActive==="boolean"&&(run.modeRevision??base.revision)>=base.revision
      ?run.planActive:base.plan?.active===true;
    const permission=active?"read-only":run?.permission??base.permissions?.effectiveValue??base.permissions?.currentValue;
    // A native run can precede the first goal/change event. Display its
    // accepted objective immediately, never fabricate a mutable goal ref.
    const acceptedGoal=run?.inputKind==="sendGoalCommand" && run.executor &&
      !visible?.nativeGoal && !goal && !base.goal ? run.text : undefined;
    const mode={...base,...(ownsGoal()?{goal:goal??null}:{}),
      ...(permission?{permissions:{currentValue:permission,effectiveValue:permission}}:{}),
      plan:supported?{active,pending:base.plan?.pending===true}:undefined,
      locked:base.locked||host.busy||!!run};
    return {mode,acceptedGoal,activity:visible?{...visible,goalOwner:ownsGoal()?executor:undefined,
      plan:supported?visible.plan:null,
      nativeGoal:executor==="dsh" && goal!==null?visible.nativeGoal:null}:undefined};
  }
  return {feature,refreshActivity,refreshGoal,goalAction,submitGoal,confirmGoalReceipt,activityView,ownsGoal,exportSession,beforeSend};
}
