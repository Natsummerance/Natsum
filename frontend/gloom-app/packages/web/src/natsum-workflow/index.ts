import type { WorkflowRunState } from "@gloom/shared/gloom-protocol-v4";
import {localValue,requestLocal} from "../natsum-workspace.js";
import type {NatsumSelection} from "../natsum-model-service.js";
import type {NatsumWorkflowContract} from "./contract.js";

async function call<T>(workspace:string,op:string,params:object):Promise<T>{
  const response=await requestLocal("workflow",{op,id:crypto.randomUUID(),...params},undefined,workspace);
  const body=await response.json();
  if(!response.ok)throw Error(body.error?.message || "无法执行工作流");
  return body.value;
}

// 中枢支持切换目标项目。请求跟随当前卡片的项目路径，不能回落到窗口上次打开的目录。
export function workflowService(selection:()=>NatsumSelection|null,executor:()=>string):NatsumWorkflowContract {
  return {
    async importDefinition(workspace,file){
      if(!file.name.endsWith(".dwf.ts")||file.size>131072)throw Error("请选择不超过 128 KiB 的 .dwf.ts 文件");
      await call(workspace,"importSaved",{name:file.name.slice(0,-7),definition:await file.text()});
    },
    inspect:(workspace,name,scope)=>call(workspace,"inspectSaved",{name,scope}),
    launch:(workspace,request,consent)=>call(workspace,"launchSaved",{...request,...consent,executor:executor(),selection:selection()}),
  };
}

async function readWorkflowRuns(sessionId: string) {
  const value = await localValue<{runs: WorkflowRunState[]; revision: number}>("gloom", {
    service: "agent", method: "conversationWorkflowRunsV4", args: [{sessionId}],
  });
  return value && Array.isArray(value.runs) ? value : undefined;
}

export function workflowProjectionFor(current: () => {id: string}, publish: () => void) {
  let projection: {owner: {id: string}; value: NonNullable<Awaited<ReturnType<typeof readWorkflowRuns>>>} | undefined;
  let request = 0;
  return {
    snapshot: () => projection?.owner === current() ? {workflowRuns:projection.value} : {},
    async refresh() {
      const owner = current();
      const ticket = ++request;
      const next = await readWorkflowRuns(owner.id).catch(() => undefined);
      if (ticket !== request || current() !== owner || !next) return;
      if (projection?.owner === owner && JSON.stringify(next) === JSON.stringify(projection.value)) return;
      projection = {owner, value:next};
      publish();
    },
  };
}

// 重新订阅时可能错过最终帧。只断开已结算的本地读取流，不取消服务端任务。
export function settleWorkflowStream<T extends {id: string; state: string; workflowStep?: unknown}>(
  active: {turn:T; controller:AbortController}, remote:T,
) {
  if (!remote.workflowStep || remote.state === "running" || active.turn.state !== "running") return false;
  Object.assign(active.turn,remote,{id:active.turn.id});
  active.controller.abort();
  return true;
}
