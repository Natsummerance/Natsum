import {
  reduceWorkflowRunsState, WORKFLOW_RUNS_LIMITS,
  type V4ConversationWorkflowRunEventsResult, type V4ConversationWorkflowRunSummary,
  type WorkflowRunState, type WorkflowRunsState,
} from "@gloom/shared/gloom-protocol-v4";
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
export function workflowService(selection:()=>NatsumSelection|null,executor:()=>string,ceiling:()=>string):NatsumWorkflowContract {
  return {
    async importDefinition(workspace,file){
      if(!file.name.endsWith(".dwf.ts")||file.size>131072)throw Error("请选择不超过 128 KiB 的 .dwf.ts 文件");
      await call(workspace,"importSaved",{name:file.name.slice(0,-7),definition:await file.text()});
    },
    inspect:(workspace,name,scope)=>call(workspace,"inspectSaved",{name,scope,permissionCeiling:ceiling()}),
    launch:(workspace,request,consent)=>call(workspace,"launchSaved",{...request,...consent,permissionCeiling:ceiling(),executor:executor(),selection:selection()}),
  };
}

type Entry = V4ConversationWorkflowRunSummary | WorkflowRunState;
const projected = (entry: Entry): entry is WorkflowRunState =>
  "nodes" in entry && Array.isArray(entry.nodes) && Array.isArray(entry.actors) && !!entry.usage;
const live = (entry: Entry) => entry.status === "running" || entry.status === "pending";

// ZCode returns a directory here. Only the native event reducer can construct
// the node, actor, phase and artifact state used by Gloom's conversation cards.
async function readJournal(sessionId: string, entry: V4ConversationWorkflowRunSummary,
    prior: WorkflowRunState | undefined, valid: () => boolean) {
  if (prior && !live(entry) && prior.status === entry.status) return prior;
  let state: WorkflowRunsState | undefined = prior && {revision: 0, runs: [prior]};
  let cursor = prior?.lastEventSequence;
  while (valid()) {
    const page = await localValue<V4ConversationWorkflowRunEventsResult>("gloom", {
      service: "agent", method: "conversationWorkflowRunEventsV4",
      args: [{sessionId, runId: entry.runId, limit: 200, ...(cursor === undefined ? {} : {afterSequence:cursor})}],
    });
    if (!valid()) return;
    const before = cursor;
    for (const event of page.events) {
      if (cursor !== undefined && event.sequence <= cursor) continue;
      cursor = event.sequence;
      state = reduceWorkflowRunsState(state, {runId:entry.runId, eventType:event.type,
        ...(entry.toolCallId ? {toolCallId:entry.toolCallId} : {}),
        sequence:event.sequence, payload:event.payload}) ?? state;
    }
    if (!page.hasMore || before === cursor) break;
  }
  const run = state?.runs[0];
  if (!run) return;
  return entry.resumable ? {...run, resumable:true as const} : run;
}

export function workflowProjectionFor(current: () => {id: string}, publish: () => void) {
  let projection: {owner: {id: string}; value: WorkflowRunsState} | undefined;
  let request = 0, disposed = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  async function refresh() {
    if (disposed) return;
    clearTimeout(timer);
    const owner = current(), ticket = ++request;
    const valid = () => !disposed && ticket === request && current() === owner;
    const previous = projection?.owner === owner ? projection.value : undefined;
    const directory = await localValue<{runs: Entry[]; revision?: number}>("gloom", {
      service: "agent", method: "conversationWorkflowRunsV4", args: [{sessionId:owner.id}],
    }).catch(() => undefined);
    if (!valid()) return;
    const entries = directory?.runs?.slice(0, WORKFLOW_RUNS_LIMITS.maxRuns);
    if (entries) {
      const runs: WorkflowRunState[] = [];
      for (const entry of entries) {
        if (!valid()) return;
        const prior = previous?.runs.find(item => item.runId === entry.runId);
        const run = projected(entry) ? entry : await readJournal(owner.id, entry, prior, valid).catch(() => prior);
        if (run) runs.push(run);
      }
      if (!valid()) return;
      if (!previous || JSON.stringify(previous.runs) !== JSON.stringify(runs)) {
        projection = {owner, value:{runs, revision:directory?.revision ?? (previous?.revision ?? 0) + 1}};
        publish();
      }
    }
    if (valid() && (entries?.some(live) || projection?.owner === owner && projection.value.runs.some(live))) {
      timer = setTimeout(() => { if (valid()) void refresh(); }, 1500);
    }
  }
  return {
    snapshot: () => projection?.owner === current() ? {workflowRuns:projection.value} : {},
    refresh,
    dispose() { disposed = true; clearTimeout(timer); projection = undefined; },
  };
}
