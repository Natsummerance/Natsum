import type { Guide, LocalTurn, ServerRun, Session } from "./contract.js";
import {readEvents,requestLocal,serviceError} from "../natsum-workspace.js";

type Snapshot={runs:ServerRun[]};
type Progress=(turn:LocalTurn,filesChanged:boolean)=>void;

export type ActiveRun = {
  controller: AbortController;
  turn: LocalTurn;
  owned?: boolean;
  submission?: Promise<Response>;
  stopping?: Promise<boolean>;
  settled?: () => void;
  stopError?: string;
};

// A cancellation receipt never closes the reader. The owner may still emit
// final tool results, or finish normally before the stop reaches the kernel.
export function stopRun(run:ActiveRun|undefined,refresh:()=>Promise<void>,publish:()=>void):Promise<boolean>{
  if(!run || run.turn.state!=="running" || run.controller.signal.aborted)return Promise.resolve(false);
  if(run.stopping)return run.stopping;
  const {turn,controller,submission}=run;
  if(!submission && !run.owned){
    // No /chat request yet. The attachment uploader observes this abort
    // before submit and releases all staged refs in its finally block.
    turn.state="completedInterrupted";
    controller.abort();
    return Promise.resolve(true);
  }
  run.stopError=undefined;
  const terminal=new Promise<boolean>(resolve=>{
    run.settled=()=>resolve(turn.state==="completedInterrupted");
  });
  const cancel=async()=>{
    try{
      // A very early click can overtake the POST. Wait for admission, with
      // a bound in case a proxy buffers headers until the first token.
      if(submission && run.owned===undefined){
        await Promise.race([submission,new Promise(resolve=>setTimeout(resolve,2500))]);
        if(controller.signal.aborted||turn.state!=="running")return turn.state==="completedInterrupted";
      }
      const deadline=AbortSignal.timeout(20000);
      const send=()=>requestLocal("chat/cancel",{requestId:turn.id},deadline);
      let result=await send();
      if(result.status===404 && submission && run.owned===undefined){
        // A submission buffered before admission cannot be stopped yet.
        // Retry only after the owner acknowledges this exact request.
        const admitted=await Promise.race([submission,new Promise<undefined>(resolve=>setTimeout(resolve,10000))]);
        if(turn.state!=="running"||controller.signal.aborted)return turn.state==="completedInterrupted";
        if(admitted?.ok && admitted.headers.get("X-Natsum-Run-Owner")==="server")result=await send();
      }
      const body=await result.json().catch(()=>null);
      if(!result.ok)throw serviceError(result.status,body?.error);
      const ack=body?.value;
      if(ack?.requestId!==turn.id || (ack.accepted!==true && ack.cancelled!==true))
        throw Error(body?.error?.message || "服务未接受停止请求");
      return true;
    }catch(error){
      if(!controller.signal.aborted&&turn.state==="running"&&run.owned)await refresh().catch(()=>{});
      if(controller.signal.aborted||turn.state!=="running")return turn.state==="completedInterrupted";
      run.stopping=undefined;
      run.stopError=error instanceof Error && error.name!=="TimeoutError" ? error.message : "停止请求超时，请重试";
      publish();
      return false;
    }
  };
  run.stopping=Promise.race([terminal,cancel()]).finally(()=>{run.settled=undefined;});
  publish();
  return run.stopping;
}

export function writesFiles(name:string) {
  return ["write_file","edit_file","make_directory","write","edit","multiedit","apply_patch","applypatch"].includes(name.toLowerCase());
}

// /chat 的响应头先于正文到达。只接收宿主确认的模式，不推测自动路由的落点。
export function admitRunMode(turn:LocalTurn,headers:Headers) {
  const rawRevision=headers.get("X-Natsum-Mode-Revision");
  const revision=rawRevision&&/^\d+$/.test(rawRevision)?Number(rawRevision):undefined;
  if(turn.modeRevision!==undefined&&(revision===undefined||revision<turn.modeRevision))return;
  if(revision!==undefined)turn.modeRevision=revision;
  const executor=headers.get("X-Natsum-Executor");
  if(executor)turn.executor=executor;
  const permission=headers.get("X-Natsum-Permission");
  if(permission)turn.permission=permission;
  const active=headers.get("X-Natsum-Plan-Active");
  if(active==="true"||active==="false")turn.planActive=active==="true";
  const mode=headers.get("X-Natsum-Native-Mode");
  if(mode){
    try{turn.nativeMode=decodeURIComponent(mode);}catch{/* 部分代理会改写头，之后以运行快照恢复。 */}
  }
}

const modeFields=["executor","permission","planActive","modeRevision","nativeMode","approvalPrompts"] as const;
function applyModeFrame(turn:LocalTurn,frame:Partial<LocalTurn>) {
  if(turn.executor&&frame.executor!==turn.executor)return false;
  if(!Number.isSafeInteger(frame.modeRevision)||(frame.modeRevision??-1)<(turn.modeRevision??0))return false;
  if(frame.modeRevision===turn.modeRevision&&turn.planActive!==undefined&&turn.permission)return false;
  for(const field of modeFields)if(frame[field]!==undefined)Object.assign(turn,{[field]:frame[field]});
  return true;
}

// 页面可能还保持着连接，但增量已在代理或浏览器里积压。快照与流共用同一请求游标，
// 快照追上后，旧事件不会重放问题、追加重复文本或把已完成工具改回运行中。
export function syncRunStream(turn:LocalTurn,remote:ServerRun,cursors:Map<string,number>,progress:Progress){
  if(remote.requestId!==turn.id || turn.state!=="running")return false;
  const prior=cursors.get(turn.id)??-1;
  if(remote.sequence<prior)return false;
  if(remote.sequence===prior && remote.state==="running"){
    // 跨窗口审批和原生退出计划可能不产生新的正文增量，同一游标只补模式字段。
    return applyModeFrame(turn,remote);
  }
  const filesChanged=remote.tools?.some(t=>t.state==="succeeded" && writesFiles(t.name) &&
    !turn.tools?.some(old=>old.id===t.id && old.state==="succeeded"));
  if((remote.modeRevision??-1)<(turn.modeRevision??-1)){
    const receipt={...remote};
    for(const field of modeFields)delete receipt[field];
    Object.assign(turn,receipt,{id:turn.id});
  }else Object.assign(turn,remote,{id:turn.id});
  cursors.set(turn.id,remote.sequence);
  progress(turn,Boolean(filesChanged));
  return true;
}

export function syncSessionRuns(current:Session,active:ActiveRun|undefined,fresh:ServerRun[],
    runSequences:Map<string,number>,progress:Progress){
  for(const remote of fresh){
    if(active && remote.requestId===active.turn.id){
      if(syncRunStream(active.turn,remote,runSequences,progress)){
        active.owned=true;
        if(remote.state!=="running")active.controller.abort();
      }
      continue;
    }
    const local=current.turns.find(turn=>turn.id===remote.requestId);
    if(local&&remote.sequence>(runSequences.get(local.id)??-1)){
      Object.assign(local,remote,{id:local.id});
      runSequences.set(local.id,remote.sequence);
    }else if(!local&&!active&&(remote.workflowStep || remote.started>(current.turns.at(-1)?.started??Infinity))){
      current.turns.push({...remote,id:remote.requestId});
      runSequences.set(remote.requestId,remote.sequence);
    }
  }
}

export function guide(turn:LocalTurn|undefined,item?:Guide){
  if(!turn || !item || item.delivery!=="guide" || !item.inputId || item.requestId!==turn.id)return;
  const list=turn.guidedInputs??=[];
  if(!list.some(row=>row.inputId===item.inputId))list.push(item);
}

// Reconnect to the admitted owner, never resubmit the original prompt.
export async function* reconnectableEvents<T extends Snapshot>(
    host:{readonly disposed:boolean;notice:string;runSequences:Map<string,number>;
      restoreInteractions(state:T,sessionId:string):void;progress:Progress;publish():void},
    sessionId:string,response:Response|undefined,turn:LocalTurn,controller:AbortController,serverOwned:boolean,initialSequence=0){
    const {runSequences,restoreInteractions,publish}=host;
    const cursor=()=>Math.max(initialSequence,runSequences.get(turn.id)??0);
    const pause=(ms:number)=>new Promise<void>(resolve=>{
      const done=()=>{clearTimeout(timer);controller.signal.removeEventListener("abort",done);resolve();};
      const timer=setTimeout(done,ms);controller.signal.addEventListener("abort",done,{once:true});
    });
    const subscribe=()=>requestLocal("runs",{op:"events",requestId:turn.id,after:cursor()},controller.signal);
    for(;;){
      try{
        // 已由服务端接收的任务，首次附加也可能断线。失败只重接读取器，不撤销交互或重发用户输入。
        response??=await subscribe();
        for await(const event of readEvents(response)){
          if(controller.signal.aborted||host.disposed)return;
          const next=Number(event.sequence??event.seq);
          if(Number.isSafeInteger(next)&&next>0){if(next<=cursor())continue;runSequences.set(turn.id,next);}
          // 计划工具调用只是请求。会话授权和标签只使用宿主完成原生审批后发出的事实。
          if(event.kind==="mode"&&!applyModeFrame(turn,event))continue;
          yield event;
          // Runs commits the terminal turn and its done/error receipt together.
          // Once the UI has applied the final state, do not wait for another
          // network chunk to unlock the composer on a half-open connection.
          if(serverOwned&&event.kind==="run_end"&&turn.state!=="running")return;
        }
        if(turn.state!=="running")return;
        throw Error("回复连接已中断");
      }catch(error){
        if(!serverOwned||controller.signal.aborted||host.disposed)throw error;
        let delay=400;
        for(;;){
          host.notice="与代理的连接已断开";publish();
          await pause(delay);controller.signal.throwIfAborted();
          if(host.disposed)return;
          try{
            const check=await requestLocal("runs",{op:"snapshot",sessionId,watch:true,requestId:turn.id},controller.signal);
            const body=await check.json();if(!check.ok)throw Error("运行状态不可用");
            const state=body.value as T,remote=state.runs.find(item=>item.requestId===turn.id&&item.sessionId===sessionId);
            if(!remote)throw Error("运行状态尚未恢复");
            controller.signal.throwIfAborted();
            if(remote.sequence>=cursor()){
              syncRunStream(turn,remote,runSequences,host.progress);
              restoreInteractions(state,sessionId);
            }
            host.notice="";publish();
            if(turn.state!=="running"){yield {kind:"settled"};return;}
            response=await subscribe();
            if(!response.ok)throw Error("运行事件暂不可用");
            break;
          }catch(reconnectError){if(controller.signal.aborted)throw reconnectError;delay=Math.min(5000,delay*2);}
        }
      }
    }
  }
