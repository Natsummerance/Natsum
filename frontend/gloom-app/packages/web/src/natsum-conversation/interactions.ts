import type {Approval, Question, RunSnapshot} from "./contract.js";

type Item = {kind:"approval";value:Approval} | {kind:"question";value:Question};
type Snapshot = {pendingApprovals?:Approval[];pendingQuestions?:Question[]};
const key = (kind:Item["kind"], requestId:string, id:string) => JSON.stringify([requestId,kind,id]);

export function interactionQueue() {
  const pending = new Map<string,Item>();
  const submitting = new Map<string,Promise<void>>();
  // ACK 可以先于原生线程的结束帧到达。仅记住当前会话中已处理的令牌，不按问题内容去重。
  const answered = new Set<string>();
  function push(item:Item) {
    const identity=key(item.kind,item.value.requestId,item.value.id);
    if (!answered.has(identity)&&!pending.has(identity)) pending.set(identity,item);
  }
  function restore(state:Snapshot,requests:Set<string>,preserve:Set<string>,sessionId:string) {
    const current = new Set<string>();
    const arrivals = new Map<string,Item[]>();
    function add(item:Item) {
      const {requestId,id}=item.value;
      if (item.value.sessionId && item.value.sessionId!==sessionId) return;
      if (!requests.has(requestId) || preserve.has(requestId)) return;
      current.add(key(item.kind,requestId,id));
      const items=arrivals.get(requestId)??[];
      items.push(item);
      arrivals.set(requestId,items);
    }
    for (const value of state.pendingApprovals??[]) add({kind:"approval",value});
    for (const value of state.pendingQuestions??[]) add({kind:"question",value});
    // 重连时服务按类别返回，按各请求自己的事件顺序恢复。已展示的卡片仍在原位置。
    for (const items of arrivals.values()) {
      items.sort((a,b)=>(a.value.sequence??0)-(b.value.sequence??0));
      for (const item of items) push(item);
    }
    for (const [id,item] of pending) {
      if (!preserve.has(item.value.requestId) && !current.has(id)) {
        pending.delete(id);
        answered.add(id);
      }
    }
  }
  function restoreLegacy(state:Snapshot,sessionId:string,active?:string) {
    const requests=[...(state.pendingApprovals??[]),...(state.pendingQuestions??[])].map(item=>item.requestId);
    restore(state,new Set(requests),new Set(active?[active]:[]),sessionId);
  }
  function restoreRuns(state:RunSnapshot,sessionId:string,cursors:ReadonlyMap<string,number>,active?:string) {
    const requests=new Set<string>(),preserve=new Set<string>();
    if(active)preserve.add(active);
    for(const row of state.runs){
      if(row.sessionId!==sessionId)continue;
      // 旧轮询只能忽略，不能撤销已到达的流式问题，也不能重新呈现已回答的那题。
      if(row.sequence<(cursors.get(row.requestId)??0)){preserve.add(row.requestId);continue;}
      preserve.delete(row.requestId);
      if(row.state==="running"||row.backgroundActive)requests.add(row.requestId);
    }
    // 沙箱工具有独立请求号，可以在没有对话轮次时申请授权。
    for(const item of [...(state.pendingApprovals??[]),...(state.pendingQuestions??[])])
      if(item.sessionId===sessionId&&item.requestId.startsWith("sandbox-tool-"))requests.add(item.requestId);
    restore(state,requests,preserve,sessionId);
  }
  function respond(kind:Item["kind"],requestId:string,id:string,send:()=>Promise<unknown>){
    const identity=key(kind,requestId,id);
    const previous=submitting.get(identity);
    if(previous)return previous;
    if(!pending.has(identity))return Promise.resolve();
    const result=send().catch((error:{status?:number;code?:string})=>{
      // 另一端已作决定时收起原卡片。网络和校验失败仍由原卡片提示并允许重试。
      if(error?.status!==409 || error.code!=="expired_"+kind)throw error;
    }).then(()=>{
      if(pending.delete(identity))answered.add(identity);
    }).finally(()=>{submitting.delete(identity);});
    submitting.set(identity,result);
    return result;
  }
  return {
    push,restoreLegacy,restoreRuns,respond,
    end(kind:Item["kind"],requestId:string,id:string) {pending.delete(key(kind,requestId,id));},
    finish(requestId:string) {
      for(const [id,item] of pending)if(item.value.requestId===requestId)pending.delete(id);
    },
    clear(){pending.clear();answered.clear();},
    first() {
      const item=pending.values().next().value;
      return {approval:item?.kind==="approval"?item.value:undefined,question:item?.kind==="question"?item.value:undefined};
    },
  };
}
