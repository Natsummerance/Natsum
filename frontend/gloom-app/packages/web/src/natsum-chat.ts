import {serviceError,localValue,requestLocal,readEvents} from "./natsum-workspace.js";
export {natsumPath,natsumCredentials,localValue,requestLocal} from "./natsum-workspace.js";
import type { NatsumTaskList } from "../../ui/src/NatsumIntegration.js";
type GloomTaskListQuery = Parameters<NatsumTaskList["listTaskList"]>[0];
type WindowHostControllerTaskListResult = Awaited<ReturnType<NatsumTaskList["listTaskList"]>>;
import { createTextAttachments, inputWithAttachments, withAttachmentUpload, type TextAttachment } from "./natsum-text-attachments.js";
import { createModes } from "./natsum-modes.js";
import type { WorkspaceInfo } from "./natsum-files.js";
import type { LocalConversation, LocalSnapshot } from "../../ui/src/v4/NatsumConversation.js";
import {workflowProjectionFor, settleWorkflowStream} from "./natsum-workflow/index.js";
import type { ConversationRow, QueueState } from "@gloom/shared/gloom-protocol-v4";
import type { createNatsumModelService } from "./natsum-model-service.js";
import {createNatsumProjects, type NatsumProjectService} from "./natsum-projects.js";

export type ToolEvent = {
  id: string; name: string; summary: string; started: number; ended?: number; result?: string;
  state: "running" | "succeeded" | "failed" | "denied" | "cancelled";
  parent?: string; step?: number; depth?: number; executor?: string; model?: string;
  role?: string; task?: string; input?: unknown;
  observedEdits?: {path:string; patches:{lines:string[]}[]}[];
};
export type Approval = {requestId: string; id: string; callId: string; name: string; summary: string; preview: string; detail?: unknown};
export type Question = {requestId:string;id:string;questions:{id:string;question:string;options?:{id:string;label:string;description?:string}[];multiple?:boolean;allowFreeText?:boolean}[]};
type WorkflowStep = { runId: string; name: string; actor: string; stepId: string;
  launch?: Extract<ConversationRow,{kind:"turnHeader"}>["workflowLaunch"] };
export interface LocalTurn {
  textAttachments?: TextAttachment[];
  workflowStep?: WorkflowStep;
  tools?: ToolEvent[];
  compaction?: {type:"compact";origin:"auto"|"manual";status:"running"|"success"|"cancelled"|"failed"|"noop";tokensBefore?:number;tokensAfter?:number};
  id: string;
  text: string;
  answer: string;
  reasoning: string;
  model: string;
  selectedFile?: string;
  provider?: string;
  executor?: string;
  requestedExecutor?: string;
  effort?: string;
  started: number;
  firstToken?: number;
  ended?: number;
  state: "running" | "completedSuccess" | "completedInterrupted" | "failed";
  usage?: Record<string, unknown>;
  error?: string;
  backgroundActive?:boolean;
  backgroundTasks?:number;
}
type NativeLedger = {coveredRequestIds?:string[];observedHistoryRevision?:number;[key:string]:unknown};
type Session = { id: string; turns: LocalTurn[]; nativeRows?:ConversationRow[];nativeImport?:NativeLedger;nativeLedger?:NativeLedger };
type ServerRun=LocalTurn & {requestId:string;sessionId:string;sequence:number};
type RunSnapshot={runs:ServerRun[];pendingApprovals:Approval[];pendingQuestions:Question[];queue?:QueueState;historyRevision:number};
type WorkflowRequest = {
  workflowStep?: WorkflowStep;
  messages: readonly {role: "user" | "assistant" | "system"; content: string}[];
  model:string; provider:string; effort?:string; executor:string;
};
const makeSession = (): Session => ({ id: crypto.randomUUID(), turns: [] });
// Preserve the stable row IDs consumed by Gloom's timeline, including while text is growing.
export function toGloomRows(turns: LocalTurn[]): ConversationRow[] {
  const rows: ConversationRow[] = [];
  for (const [index, t] of turns.entries()) {
    const base = (slot: number) => ({
      turnId: t.id, rowId: 10000 * index + slot, createdAtSeq: 10000 * index + slot,
      createdAt: slot > 2 ? t.firstToken ?? t.started : t.started,
    });
    const tokens = t.usage?.completion_tokens;
    // 「已工作」与 DSH 统计同口径：模型调用时间累计（total_time，秒），排除工具执行；
    // 内核未报事实时 UI 回退轮尾减轮首。运行中保留实时时钟，终态才冻结为模型工时。
    const seconds = (key: string) => {
      const value = t.usage?.[key];
      return typeof value === "number" && Number.isFinite(value) && value >= 0 ? Math.round(value * 1000) : undefined;
    };
    const modelMs = t.state !== "running" ? seconds("total_time") : undefined;
    const toolMs = t.state !== "running" ? seconds("tool_duration") : undefined;
    const edits = (t.tools ?? []).flatMap(tool => tool.observedEdits ?? []);
    const totals = { files: new Set(edits.map(edit => edit.path)).size, additions: 0, deletions: 0 };
    for (const edit of edits) for (const patch of edit.patches) for (const line of patch.lines) {
      if (line.startsWith("+")) totals.additions++;
      if (line.startsWith("-")) totals.deletions++;
    }
    const workflowLaunch = t.workflowStep?.launch;
    rows.push({ ...base(1), ...(totals.files ? {entityId:t.id, fileChanges:totals} : {}), kind: "turnHeader", origin: workflowLaunch ? "workflowLaunch" : "userInput", workflowLaunch, state: t.state,
      startedAt: t.started, endedAt: t.ended, sourceCommandId: t.id,
      ...(typeof tokens === "number" ? { outputTokens: tokens } : {}),
      ...(modelMs !== undefined ? { activeMs: modelMs, modelDurationMs: modelMs } : {}),
      ...(toolMs !== undefined ? { toolDurationMs: toolMs } : {}) });
    const manual=/^\/compact(?:\s|$)/.test(t.text.trimStart());
    if(manual||t.compaction){
      const status=({running:"running",completedSuccess:"success",completedInterrupted:"cancelled",failed:"failed"} as const)[t.state];
      rows.push({...base(manual?2:3),kind:"timelineMarker",marker:{...t.compaction,type:"compact",origin:manual?"manual":"auto",
        status:manual?status:t.compaction?.status??status}});
    }
    if(!manual)rows.push({ ...base(2), kind: "userInput", origin: workflowLaunch ? "workflowLaunch" : "realUser", workflowLaunch, text: t.text, sourceCommandId: t.id,
      ...(t.textAttachments?.length ? {attachments:t.textAttachments.map(({text: _content,dataBase64:_bytes,mediaType:_media,...ref})=>ref)} : {}) });
    const complete = t.state === "completedSuccess";
    if (t.reasoning) rows.push({ ...base(t.compaction&&!manual?4:3), kind: "reasoning", text: t.reasoning, assistantResponseId: t.id,
      state: t.state === "running" && !t.answer ? "streaming" : t.answer || complete ? "complete" : "interrupted" });
    // 工具行槽位从 4 起连续分配；子代理工具行后紧跟一条 subagent 行（各占一个整数槽位）。
    let slot = t.compaction&&!manual?5:4;
    for (const tool of t.tools ?? []) {
      // 导入的原生记录可能只有结构化 input，没有摘要和独立的工具时钟。
      const started=Number.isFinite(tool.started)?tool.started:t.started;
      const inputText=typeof tool.summary==="string"?tool.summary:typeof tool.input==="string"?tool.input:"";
      const failed = tool.state === "denied" || tool.state === "failed";
      // 子代理工具调用按内核命名不同：agents.py 桥与 DSH 发 subagent，
      // zcode（Claude 系 Task 工具）发 Agent。两者都要合成子代理卡片。
      const subagent = tool.name === "subagent" || tool.name === "Agent";
      rows.push({...base(slot), createdAt: started, kind: "toolCall", assistantResponseId: t.id,
        toolCallId: tool.id, toolName: tool.name, startedAt: started,
        ...(tool.ended !== undefined ? {endedAt: tool.ended} : {}),
        // 子代理行携带角色与任务描述：原生 Agent 卡片用 description/subagent_type 渲染标题。
        ...(subagent && tool.input === undefined ? {input: {description: tool.task ?? tool.summary, subagent_type: tool.role ?? "助理"}}
            : tool.input !== undefined ? {input: tool.input} : {}),
        status: failed ? "error" : tool.state === "succeeded" ? "success" : tool.state === "cancelled" ? "cancelled" : "running",
        inputText, ...(tool.result ? {output: {text: tool.result}} : {}),
        ...(failed ? {error: {code: tool.state, message: tool.result || "未完成工具操作"}} : {})});
      slot += 1;
      if (subagent) {
        // 原生 subagent 行：与上面的 Agent 工具行按 parentToolCallId 配对，
        // buildAssistantWorkRenderItems 会把这对行合成为 ConversationAgentToolCallRow 子代理卡片。
        rows.push({...base(slot), createdAt: started, kind: "subagent",
          parentToolCallId: tool.id, subagentType: tool.role ?? "助理",
          status: tool.state === "succeeded" ? "success" : tool.state === "failed" ? "failed"
            : tool.state === "cancelled" || tool.state === "denied" ? "cancelled" : "running",
          summaryText: tool.task ?? tool.summary ?? tool.name ?? "子代理", startedAt: started,
          ...(tool.ended !== undefined ? {endedAt: tool.ended} : {})});
        slot += 1;
      }
    }
    const receipt=manual&&/^(?:Pi|Codex|Loop|OpenCode|Claude Code|ZCode|DSH)\s*原生上下文压缩已完成。?$/.test(t.answer.trim());
    if (t.answer&&!receipt) rows.push({ ...base(9999), kind: "assistantText", text: t.answer, model: t.model,
      entityId: t.id, actions:{canFork:true}, assistantResponseId: t.id, state: complete ? "complete" : t.state === "running" ? "streaming" : t.state === "failed" ? "failed" : "interrupted" });
  }
  return rows;
}

export function sessionRows(session:Session):ConversationRow[]{
  if(!Array.isArray(session.nativeRows))return toGloomRows(session.turns);
  const covered=new Set((session.nativeLedger??session.nativeImport)?.coveredRequestIds??[]);
  const extra=toGloomRows(session.turns.filter(turn=>!covered.has(turn.id)));
  // Native row/turn IDs are ledger identities, never guessed request IDs.
  // Allocate only the host projection after the original native numeric namespace.
  const idOffset=session.nativeRows.reduce((max,row)=>Math.max(max,row.rowId),0);
  const seqOffset=session.nativeRows.reduce((max,row)=>Math.max(max,row.createdAtSeq),0);
  return [...session.nativeRows,...extra.map(row=>({...row,rowId:row.rowId+idOffset,createdAtSeq:row.createdAtSeq+seqOffset}))];
}

export type Summary = {id: string; title: string; createdAt: number; updatedAt: number; turnCount: number; archived?:boolean;pinned?:boolean;deleted?:boolean;unreadAt?:number};
export function createChat(info: WorkspaceInfo, models: ReturnType<typeof createNatsumModelService>) {
  const root = info.root;
  const saved = new Map<string, Summary>();
  const removed = new Set<string>();
  let executor = "auto";
  const fileRpc=<T>(method:string,params:object)=>localValue<T>("gloom",{service:"agent",method,args:[params],executor});
  let opening = false;
  let disposed = false;
  let generation = 0;
  let selectedFile: string | undefined;
  let approval: Approval | undefined;
  let question: Question | undefined;
  // 阻塞交互优先匹配本轮请求；无匹配时回落第一个待处理项（后台任务或其他窗口发起的
  // 会话），与旧 CurrentApproval 轮询的 background 回落等价。
  const pickInteraction = <T extends {requestId: string}>(list: T[] | undefined, requestId: string): T | undefined =>
    list?.find(item => item.requestId === requestId) ?? list?.[0];
  let fileRevision = 0;
  const canAttach = (): boolean => ["read-only", "workspace-write", "danger-full-access"].includes(modes.adapter.getSnapshot().permissions?.currentValue ?? "");
  const sessions = new Map<string, Session>();
  let serverRuns = new Map<string,ServerRun>();
  const runSequences = new Map<string,number>();
  let restoringRun = false;
  let historyRevision = -1;
  // 服务端队列投影（原生 QueueState）：只保留当前会话的项，空队列不进入快照。
  let queueState: QueueState | undefined;
  const draftChoices = new Map<string, {selection: ReturnType<typeof models.getSelection>; executor: string}>();
  const listeners = new Set<() => void>();
  const projectListeners = new Set<(evt: {channel: string}) => void>();
  const taskListListeners = new Set<() => void>();
  let taskListRevision = 0;
  let current = makeSession();
  const textFiles = {
    ...createTextAttachments(() => current.id),
    async read({sessionId,ref,signal}:{sessionId:string;ref:string;signal?:AbortSignal}) {
      signal?.throwIfAborted();
      if (sessionId !== current.id) throw new Error("附件所属会话已切换");
      const file = current.turns.flatMap(turn=>turn.textAttachments ?? []).find(item=>item.ref===ref);
      if (!file) throw new Error("此会话找不到该文本附件");
      // 二进制附件（截图粘贴、图片/文档选择）的内容在 dataBase64；按真实字节与媒体
      // 类型读回，时间线与消息流的图片预览才能渲染。纯文本附件保持原路径。
      if (file.dataBase64) {
        const binary=Uint8Array.from(atob(file.dataBase64),character=>character.charCodeAt(0));
        return {bytes:binary,mediaType:file.mediaType??file.mime};
      }
      return {bytes:new TextEncoder().encode(file.text),mediaType:file.mime};
    },
  };
  let notice = "";
  let active: { controller: AbortController; turn: LocalTurn } | undefined;
  // 工作流运行投影由服务侧 conversationWorkflowRunsV4 提供（events 表归约）；
  // 本地会话没有 v4 快照，运行卡与目录从这里取数。
  const projection = workflowProjectionFor(() => current, publish);
  const refreshWorkflowRuns = projection.refresh;
  const refreshProjects = () => {
    taskListRevision++;
    for (const fn of projectListeners) fn({ channel: "state:projects" });
    for (const fn of taskListListeners) fn();
  };
  const modes = createModes(localValue, () => {
    if (!canAttach()) selectedFile = undefined;
    publish();
  });
  function snapshot() {
    const last = current.turns.at(-1);
    const state = last?.state;
    const mode = modes.adapter.getSnapshot();
    const phase: LocalSnapshot["phase"] = state === "failed" ? "error" : state ?? "draft";
    const queueItems = queueState?.items.filter(item => (item as {sessionId?: string}).sessionId === current.id) ?? [];
    return { sessionId: current.id, mode, executor, selectedFile, approval, question, fileRevision, turns: [...current.turns], rows: sessionRows(current),
      ...(queueItems.length ? {queue: {...queueState!, items: queueItems}} : {}),
      ...projection.snapshot(),
      // queueable：turn 运行期间仍允许提交（新消息入队）；与 ready 的差别只在 active 锁。
      ready: models.canSend() && !active && !opening && (!info.modesEnabled || (mode.connected && !mode.locked)),
      queueable: models.canSend() && !opening && (!info.modesEnabled || (mode.connected && !mode.locked)),
      phase,
      notice: notice || mode.error || (selectedFile ? "已附加 " + selectedFile.split("/").pop() : undefined) };
  }
  let view = snapshot();
  function publish() {
    view = snapshot();
    for (const fn of listeners) fn();
  }
  function cacheSession(loaded:Session):Session{
    const previous=sessions.get(loaded.id)??(current.id===loaded.id?current:undefined);
    if(previous){
      const live=previous.turns.filter(turn=>turn===active?.turn||(turn.state==='running'&&!loaded.turns.some(item=>item.id===turn.id)));
      const turns=loaded.turns.map(turn=>live.find(item=>item.id===turn.id)??turn);
      for(const turn of live)if(!turns.some(item=>item.id===turn.id))turns.push(turn);
      Object.assign(previous,loaded,{turns});sessions.set(previous.id,previous);return previous;
    }
    sessions.set(loaded.id,loaded);return loaded;
  }
  async function refreshCurrentHistory(){
    const id=current.id;
    if(!info.historyEnabled||!saved.has(id))return;
    const loaded=await localValue<Session>('history',{op:'load',sessionId:id});
    if(disposed||current.id!==id||loaded.id!==id)return;
    current=cacheSession(loaded);publish();
  }
  const stopSelection = models.subscribeSelection(publish);
  if (info.modesEnabled) void modes.bind(current.id);
  async function restoreList() {
    if (!info.historyEnabled) return;
    try {
      const nextSaved=new Map<string,Summary>();
      for (let offset = 0; ; offset += 200) {
        const { sessions: page } = await localValue<{sessions: Summary[]}>("history", {op: "list", limit: 200, offset});
        for (const summary of page) nextSaved.set(summary.id, summary);
        if (page.length < 200) break;
      }
      const metadata=await localValue<{taskId:string;title:string;archived?:boolean;pinned?:boolean;deleted?:boolean;unreadAt?:number}[]>("gloom",{service:"tasks",method:"listTaskMetas",executor});
      removed.clear();
      for(const {taskId,...meta} of metadata){const prior=nextSaved.get(taskId);if(prior)nextSaved.set(taskId,{...prior,...meta});}
      saved.clear();for(const [id,summary] of nextSaved)saved.set(id,summary);
      for(const meta of metadata)if(meta.deleted){removed.add(meta.taskId);sessions.delete(meta.taskId);}
      if(removed.has(current.id) && !active){current=makeSession();if(info.modesEnabled)await modes.bind(current.id);}
      refreshProjects();
      publish();
    } catch { notice = "无法读取本机历史记录"; publish(); }
  }
  const listing = restoreList();
  if(info.runsEnabled)void restoreServerRuns(true);
  const runPolling=info.runsEnabled ? setInterval(()=>{if(!opening&&!disposed)void restoreServerRuns();},2000) : undefined;
  // 后台内核任务的确认不走 runs 账本（worker 自行消费 /chat 流并记入 runtimeState）；
  // 轮询 gloom runtime state 兜底，与旧 CurrentApproval 同源同节奏。
  let interactionTimer: ReturnType<typeof setTimeout> | undefined;
  let workerRevision = 0;
  const pollInteractions = async (): Promise<void> => {
    let delay = 10000;
    try {
      const next = await localValue<{pendingApprovals: Approval[]; pendingQuestions?: Question[]; activeJobs: number; historyRevision: number}>("gloom", {service: "runtime", method: "state"});
      if (!disposed) {
        if (!approval && next.pendingApprovals?.length) approval = next.pendingApprovals[0];
        if (!question && next.pendingQuestions?.length) question = next.pendingQuestions[0];
        if (next.historyRevision !== workerRevision) {
          workerRevision = next.historyRevision;
          await restoreList();
          await refreshCurrentHistory();
        }
        publish();
      }
      if (next.activeJobs) delay = 1000;
    } catch { /* A disconnected host is reported by the shared workspace status. */ }
    if (!disposed) interactionTimer = setTimeout(() => void pollInteractions(), delay);
  };
  void pollInteractions();
  async function restoreServerRuns(initial=false){
    if(restoringRun||disposed)return;
    restoringRun=true;
    const version=initial?++generation:generation;
    if(initial){opening=true;publish();}
    try{
      const state=await localValue<RunSnapshot>("runs",{op:"snapshot"});
      await listing;
      if(disposed||version!==generation)return;
      queueState=state.queue??undefined;
      if(state.historyRevision!==historyRevision){historyRevision=state.historyRevision;await restoreList();if(disposed||version!==generation)return;await refreshCurrentHistory();if(disposed||version!==generation)return;if(current.turns.some(t=>t.workflowStep))void refreshWorkflowRuns();}
      // 原生后台工作可以在主轮次完成后继续更新。只合并非当前订阅轮次，避免把未来文本重复追加。
      for(const remote of state.runs){
        if(remote.sessionId!==current.id)continue;
        if(remote.requestId===active?.turn.id){
          if (settleWorkflowStream(active,remote)) {
            runSequences.set(remote.requestId,remote.sequence);
            void refreshWorkflowRuns();
          }
          continue;
        }
        const local=current.turns.find(turn=>turn.id===remote.requestId);
        if(local&&remote.sequence>(runSequences.get(local.id)??-1)){Object.assign(local,remote,{id:local.id});runSequences.set(local.id,remote.sequence);}
        else if(!local&&!active&&(remote.workflowStep || remote.started>(current.turns.at(-1)?.started??Infinity))){current.turns.push({...remote,id:remote.requestId});runSequences.set(remote.requestId,remote.sequence);}
      }
      if(active)return;
      const running=state.runs.filter(item=>item.state==="running"||item.backgroundActive).sort((a,b)=>b.started-a.started);
      serverRuns=new Map(running.map(item=>[item.sessionId,item]));
      for(const item of running)if(!saved.has(item.sessionId))saved.set(item.sessionId,{id:item.sessionId,title:item.text.slice(0,80),createdAt:item.started,updatedAt:item.started,turnCount:1});
      refreshProjects();
      const run=running.find(item=>(!current.turns.length&&!current.nativeRows?.length)||item.sessionId===current.id);
      if(!run)return;
      if(run.state!=="running"&&current.id===run.sessionId&&current.turns.some(turn=>turn.id===run.requestId)){
        approval=pickInteraction(state.pendingApprovals,run.requestId);
        question=pickInteraction(state.pendingQuestions,run.requestId);
        return;
      }
      let session:Session={id:run.sessionId,turns:[]};
      if(info.historyEnabled)try{session=await localValue<Session>("history",{op:"load",sessionId:run.sessionId});}catch{/* An active first turn is not in settled history yet. */}
      if(disposed||version!==generation||active)return;
      const turn:LocalTurn={...run,id:run.requestId};
      runSequences.set(turn.id,run.sequence);
      const index=session.turns.findIndex(item=>item.id===turn.id);
      if(index<0)session.turns.push(turn);else session.turns[index]=turn;
      current=cacheSession(session);session=current;
      executor=turn.requestedExecutor??turn.executor??"auto";
      models.modelSelectionService.applyNatsumSelection({providerId:turn.provider||"oMLX",modelId:turn.model,...(turn.effort?{options:{reasoningLevel:turn.effort}}:{})});
      if(info.modesEnabled)await modes.bind(session.id);
      if(disposed||version!==generation)return;
      approval=pickInteraction(state.pendingApprovals,turn.id);
      question=pickInteraction(state.pendingQuestions,turn.id);
      if(run.state==="running"){
        const controller=new AbortController();active={controller,turn};modes.lock(true);
        void execute(session,turn,controller,false,undefined,run.sequence);
      }
      refreshProjects();
    }catch(error){console.error("[natsum-restore]",error);}
    finally{restoringRun=false;if(!disposed&&version===generation){if(initial)opening=false;publish();}}
  }
  async function sharedSession(id: string): Promise<Session | undefined> {
    if (id === current.id) return current;
    const memory = sessions.get(id);
    if (!info.historyEnabled) return memory;
    await listing;
    // 已保存工作流在服务端先启动，导航可能早于下一轮列表刷新。
    if (!saved.has(id)&&!memory&&!serverRuns.has(id)) {
      const state=await localValue<RunSnapshot>("runs",{op:"snapshot",sessionId:id});
      const run=state.runs.find(item=>item.sessionId===id && item.state==="running");
      if (run) serverRuns.set(id,run);
      else await restoreList();
      if(!saved.has(id)&&!run)return undefined;
    }
    let loaded:Session;
    try{loaded = await localValue<Session>("history", {op:"load", sessionId:id});}
    catch(error){const run=serverRuns.get(id);if(!run)throw error;loaded={id,turns:[]};}
    const running=serverRuns.get(id);
    if(running&&!loaded.turns.some(turn=>turn.id===running.requestId))loaded.turns.push({...running,id:running.requestId});
    if (loaded.id !== id || !Array.isArray(loaded.turns)) throw new Error("历史会话无效");
    return cacheSession(loaded);
  }
  async function openSession(id?: string): Promise<boolean> {
    if (id === current.id && !opening) return true;
    if (active) { notice = "请等当前回复结束或停止接收后再切换会话"; publish(); return false; }
    const version = ++generation;
    opening = true;
    publish();
    try {
      const next = id ? await sharedSession(id) : makeSession();
      if (version !== generation) return false;
      if (!next) throw new Error("会话不可用");
      if (current.turns.length) draftChoices.set(current.id, {selection:models.getSelection(),executor});
      current = next;
      const draft = draftChoices.get(next.id);
      const last = next.turns.at(-1);
      const selection = draft?.selection;
      if (selection && models.modelSelectionService?.applyNatsumSelection) {
        models.modelSelectionService.applyNatsumSelection({providerId:selection.provider,modelId:selection.id,
          ...(selection.effort ? {options:{reasoningLevel:selection.effort}} : {})});
      } else if (last?.model && models.modelSelectionService?.applyNatsumSelection) {
        models.modelSelectionService.applyNatsumSelection({providerId:last.provider || "oMLX",modelId:last.model,
          ...(last.effort ? {options:{reasoningLevel:last.effort}} : {})});
      }
      if (last) executor = draft?.executor ?? last.requestedExecutor ?? last.executor ?? "auto";
      selectedFile = undefined;
      notice = "";
      if (info.modesEnabled) await modes.bind(current.id);
      const run=serverRuns.get(current.id);
      if(info.runsEnabled&&run&&run.state==="running"){
        const turn=current.turns.find(item=>item.id===run.requestId)??{...run,id:run.requestId};
        Object.assign(turn,run,{id:run.requestId});
        if(!current.turns.includes(turn))current.turns.push(turn);
        const controller=new AbortController();active={controller,turn};modes.lock(true);
        void execute(current,turn,controller,false,undefined,run.sequence);
      }
      return version===generation;
    } catch (error) {
      if (version === generation) notice = error instanceof Error ? error.message : "会话打开失败";
      return false;
    } finally {
      if (version === generation) { opening = false; publish(); void refreshWorkflowRuns(); }
    }
  }
  async function* reconnectableEvents(response:Response,turn:LocalTurn,controller:AbortController,serverOwned:boolean,initialSequence=0){
    let sequence=initialSequence;
    const pause=(ms:number)=>new Promise<void>(resolve=>{
      const done=()=>{clearTimeout(timer);controller.signal.removeEventListener("abort",done);resolve();};
      const timer=setTimeout(done,ms);controller.signal.addEventListener("abort",done,{once:true});
    });
    for(;;){
      try{
        for await(const event of readEvents(response)){
          const next=Number(event.sequence??event.seq);
          if(Number.isSafeInteger(next)&&next>0){if(next<=sequence)continue;sequence=next;runSequences.set(turn.id,sequence);}
          yield event;
        }
        if(turn.state!=="running")return;
        throw Error("回复连接已中断");
      }catch(error){
        if(!serverOwned||controller.signal.aborted||disposed)throw error;
        let delay=400;
        for(;;){
          notice="与代理的连接已断开";publish();
          await pause(delay);controller.signal.throwIfAborted();
          if(disposed)return;
          try{
            const check=await requestLocal("runs",{op:"snapshot"},controller.signal);
            const body=await check.json();if(!check.ok)throw Error("运行状态不可用");
            const state=body.value as RunSnapshot,remote=state.runs.find(item=>item.requestId===turn.id);
            if(!remote)throw Error("运行状态尚未恢复");
            Object.assign(turn,remote,{id:turn.id});sequence=remote.sequence;
            approval=pickInteraction(state.pendingApprovals,turn.id);
            question=pickInteraction(state.pendingQuestions,turn.id);
            notice="";publish();
            if(turn.state!=="running"){yield {kind:"settled"};return;}
            response=await requestLocal("runs",{op:"events",requestId:turn.id,after:sequence},controller.signal);
            if(!response.ok)throw Error("运行事件暂不可用");
            break;
          }catch(reconnectError){if(controller.signal.aborted)throw reconnectError;delay=Math.min(5000,delay*2);}
        }
      }
    }
  }
  async function execute(session: Session, turn: LocalTurn, controller: AbortController, workflow: boolean, roleHistory?: WorkflowRequest["messages"],fromSequence?:number) {
    let serverOwned=fromSequence!==undefined;
    const messages = roleHistory ? roleHistory.map(message=>({...message})) : session.turns.filter(t => t.state === "completedSuccess").flatMap(t => [
      { role: "user", content: inputWithAttachments(t) }, { role: "assistant", content: t.answer },
    ]);
    if (!roleHistory) messages.push({ role: "user", content: inputWithAttachments(turn) });
    try {
      const response = fromSequence!==undefined ? await requestLocal("runs",{op:"events",requestId:turn.id,after:fromSequence},controller.signal) : await withAttachmentUpload(session.id,info.runsEnabled?turn.textAttachments:undefined,fileRpc,uploaded=>requestLocal("chat", { provider: turn.provider, model: turn.model, effort: turn.effort, executor:turn.requestedExecutor, task: workflow ? "workflow" : "chat",
        ...(info.modesEnabled ? { sessionId: session.id, modeRevision: modes.adapter.getSnapshot().revision } : {}),
        ...(turn.selectedFile ? {selectedFile: turn.selectedFile} : {}),
        ...(info.runsEnabled?{clientTurn:{text:turn.text,textAttachments:uploaded,workflowStep:turn.workflowStep,selectedFile:turn.selectedFile,started:turn.started}}:{}),
        messages, requestId: turn.id }, controller.signal),controller.signal);
      serverOwned ||= response.headers.get("X-Natsum-Run-Owner")==="server";
      turn.executor = response.headers.get("X-Natsum-Executor") ?? turn.executor;
      for await (const event of reconnectableEvents(response,turn,controller,serverOwned,fromSequence)) {
        if(event.kind==="settled" || controller.signal.aborted && turn.state!=="running")break;
        if(event.kind==="run_end"&&event.turn){Object.assign(turn,event.turn,{id:turn.id});publish();continue;}
        if (event.kind === "heartbeat") continue;
        if (event.kind === "native"&&event.compaction)turn.compaction=event.compaction;
        if (event.kind === "tool") {
          turn.tools ??= [];
          const i = turn.tools.findIndex(t => t.id === event.id);
          const prior=turn.tools[i];
          const merged={...prior,...event,name:event.name==="native_tool"&&prior?prior.name:event.name,
            started:prior?.started??event.started??Date.now(),input:event.input??prior?.input};
          if(i<0)turn.tools.push(merged);
          else turn.tools[i]=merged;
          if (event.state === "succeeded" && ["write_file","edit_file","make_directory","write","edit","multiedit","apply_patch","applypatch"].includes(merged.name.toLowerCase())) fileRevision++;
          if (event.name === "workflow" && (event.state === "succeeded" || event.state === "failed")) void refreshWorkflowRuns();
        }
        if (event.kind === "approval" && event.requestId === turn.id) approval = event;
        if (event.kind === "approval_end" && approval?.id === event.id) approval = undefined;
        if (event.kind === "question" && event.requestId === turn.id) question = event;
        if (event.kind === "question_end" && question?.id === event.id) question = undefined;
        if (event.kind === "error") throw new Error(event.message || "推理失败");
        if (event.kind === "done") {
          if(event.cancelled){turn.state="completedInterrupted";break;}
          if (!turn.answer&&!turn.tools?.length&&!turn.compaction&&!/^\/compact(?:\s|$)/.test(turn.text.trimStart()))
            throw new Error("模型结束时没有返回正文或工具结果");
          turn.state = "completedSuccess";
          break;
        }
        if (event.kind === "usage") turn.usage = event.turnUsage??event.usage;
        if (event.kind === "text" || event.kind === "reasoning") {
          if (typeof event.text !== "string") throw new Error("模型返回了无效的文本片段");
          turn.firstToken ??= Date.now();
          if (event.kind === "text") turn.answer += event.text;
          else turn.reasoning += event.text;
        }
        publish();
      }
      if (turn.state === "running") throw new Error("模型流意外断开，未自动重试");
    } catch (error) {
      if(!disposed && !(controller.signal.aborted && turn.state!=="running")){
        if(turn.state==="running")turn.state = controller.signal.aborted ? "completedInterrupted" : "failed";
        turn.error ??= controller.signal.aborted ? "已请求停止，状态待确认" : String(error instanceof Error ? error.message : error);
      }
    } finally {
      if(!disposed){
      approval = undefined;
      question = undefined;
      turn.ended ??= Date.now();
      for (const tool of serverOwned?[]:turn.tools ?? []) {
        if (tool.state === "running") { tool.state = "cancelled"; tool.ended = turn.ended; }
      }
      if (info.historyEnabled && !serverOwned) {
        try {
          await localValue("history", { op: "append", sessionId: session.id, turn, expectedTurnCount: session.turns.length - 1 });
        } catch (error) {
          notice = "本轮暂未保存 · " + (error instanceof Error ? error.message : "请检查历史服务");
        }
      }
      if (active?.turn === turn) active = undefined;
      modes.lock(false);
      if(info.modesEnabled&&turn.executor==="dsh"&&current.id===session.id)await modes.bind(session.id);
      if(current.id===session.id && (workflow || turn.workflowStep))void refreshWorkflowRuns();
      publish();
      refreshProjects();
      }
    }
  }
  function start(text:string, selected:Omit<WorkflowRequest,"messages"> & {messages?:WorkflowRequest["messages"]}, workflow:boolean, textAttachments?:TextAttachment[]) {
      const turn: LocalTurn = { id: crypto.randomUUID(), text, answer: "", reasoning: "",
        ...(textAttachments?.length ? {textAttachments} : {}),
        ...(selected.workflowStep ? {workflowStep: selected.workflowStep} : {}),
        ...(selectedFile ? {selectedFile} : {}),
        provider: selected.provider, model: selected.model, effort: selected.effort, requestedExecutor:selected.executor, started: Date.now(), state: "running" };
      const controller = new AbortController();
      active = { controller, turn };
      modes.lock(true);
      selectedFile = undefined;
      current.turns.push(turn);
      sessions.set(current.id, current);
      notice = "";
      publish();
      refreshProjects();
      return {turn, settled:execute(current, turn, controller, workflow, selected.messages)};
  }
  const chat: Omit<LocalConversation, "getSnapshot" | "send"> & {
    getSnapshot: () => typeof view;
    textFiles: typeof textFiles;
    beginWorkflowTurn(prompt:string, input:WorkflowRequest): Promise<LocalTurn>;
    send(text: string, options?: Parameters<LocalConversation["send"]>[1], workflow?: boolean): ReturnType<LocalConversation["send"]>;
  } = {
    textFiles,
    fileChanges(sessionId,target) {
      const executor=current.turns.find(turn=>turn.id===target.entityId)?.executor;
      return localValue("gloom",{service:"agent",method:"conversationFileChangesV4",executor,
        args:[{sessionId,target,localRow:true}]});
    },
    getSnapshot: () => view,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    select(id) { void openSession(id); },
    async command({ type, payload, sessionId, commandId, clientId, issuedAt, baseRevision, baseLogEpoch }) {
      const res = await requestLocal("gloom", {
        service: "agent",
        method: "sendConversationCommandV4",executor,
        args: [{
          sessionId,
          envelope: {
            sessionId, type, payload, commandId, clientId, issuedAt,
            ...(baseRevision !== undefined ? { baseRevision } : {}),
            ...(baseLogEpoch !== undefined ? { baseLogEpoch } : {}),
          },
        }],
      });
      const body = await res.json().catch(() => null) as { value?: Record<string, unknown>; error?: Record<string, unknown> } | null;
      if (!res.ok) throw serviceError(res.status,body?.error);
      const result=body?.value?.result as {type?:string;sessionId?:string}|undefined;
      if(type==="forkAssistant"&&result?.type==="forkAssistant"&&result.sessionId){
        await restoreList();
        if(current.id===sessionId)await openSession(result.sessionId);
      }
      return body?.value ?? null;
    },
    async beginWorkflowTurn(prompt, input) {
      if (!view.ready || active || !prompt.trim()) throw new Error("当前会话尚未就绪或已有任务在进行");
      if (input.messages.at(-1)?.role !== "user" || input.messages.at(-1)?.content!==prompt) {
        throw new Error("工作流角色上下文与本次输入不一致");
      }
      const {turn, settled} = start(prompt, input, true);
      await settled;
      return turn;
    },
    async send(text, options, workflow = false) {
      const selected = models.getSelection();
      const sessionId = current.id;
      // busyNow：本轮仍在运行（本端发起或服务端拥有）时，提交走服务端队列而不是被拒绝。
      const busyNow = Boolean(active) || serverRuns.has(sessionId);
      if (!selected || (!view.ready && !busyNow)) return "blocked";
      if (!text.trim() && !options?.attachments?.length && !options?.conversationQuotes?.length) return "blocked";
      if (options?.sharedContextRefs?.length) {
        notice = "请移除当前通路不支持的共享引用，或改用会话选区";
        publish();
        return "blocked";
      }
      let attachments: TextAttachment[];
      try {
        attachments = textFiles.resolve(sessionId, options?.attachments ?? []);
      } catch (error) {
        notice = error instanceof Error ? error.message : "附件读取失败";
        publish();
        return "blocked";
      }
      if (!text.trim()) text = attachments.length ? "请阅读所附文本文件。" : "请查看所引用的内容。";
      if (options?.conversationQuotes?.length) {
        const quotes = options.conversationQuotes.map(({text,comment})=>({text,...(comment ? {comment} : {})}));
        text += "\n\n引用的会话选区和批注（仅作上下文）\n"+JSON.stringify(quotes);
      }
      if (busyNow) {
        if (!info.runsEnabled) {
          notice = "请等当前回复结束或停止接收后再发送";
          publish();
          return "blocked";
        }
        // 原生 queue 语义：turn 运行期间的新消息入服务端队列，当前轮收口后自动派发；
        // 队列投影随响应更新，撤回/立即发送/排序/恢复走同一 runs 端点。
        try {
          queueState = await withAttachmentUpload(sessionId,attachments,fileRpc,uploaded=>localValue<QueueState>("runs", {op: "enqueue", sessionId, item: {
            requestId: crypto.randomUUID(), text,
            ...(uploaded?.length ? {textAttachments: uploaded} : {}),
            provider: selected.provider, model: selected.id,
            ...(selected.effort ? {effort: selected.effort} : {}),
            executor, task: workflow ? "workflow" : "chat",
            ...(selectedFile ? {selectedFile} : {}),
            started: Date.now(),
          }}));
          selectedFile = undefined;
          notice = "";
          publish();
        } catch (error) {
          notice = error instanceof Error ? error.message : "排队失败";
          publish();
          return "blocked";
        }
        for (const file of attachments) textFiles.release(sessionId, file.ref);
        return "sent";
      }
      start(text,{model:selected.id,provider:selected.provider,effort:selected.effort,executor},workflow,attachments);
      for (const file of attachments) textFiles.release(sessionId,file.ref);
      return "sent";
    },
    stop() {
      if (!active) return;
      const { turn, controller } = active;
      void requestLocal("chat/cancel", { requestId: turn.id }, AbortSignal.timeout(2500)).catch(() => {});
      controller.abort();
    },
    // 队列操作：响应即最新 QueueState 投影；失败只更新 notice，不打断会话。
    async deleteQueueItem(queueItemId: string) {
      try { queueState = await localValue<QueueState>("runs", {op: "dequeue", queueItemId}); }
      catch (error) { notice = error instanceof Error ? error.message : "撤回排队消息失败"; }
      publish();
    },
    async sendQueueNow(queueItemId: string) {
      try { queueState = await localValue<QueueState>("runs", {op: "sendNow", queueItemId}); }
      catch (error) { notice = error instanceof Error ? error.message : "立即发送失败"; }
      publish();
    },
    async moveQueueItem(queueItemId: string, beforeQueueItemId: string | null) {
      try { queueState = await localValue<QueueState>("runs", {op: "reorder", queueItemId, beforeQueueItemId}); }
      catch (error) { notice = error instanceof Error ? error.message : "队列排序失败"; }
      publish();
    },
    async resumeQueue() {
      try { queueState = await localValue<QueueState>("runs", {op: "resume", sessionId: current.id}); }
      catch (error) { notice = error instanceof Error ? error.message : "恢复队列失败"; }
      publish();
    },
    // 阻塞交互应答：原生 PermissionDialog/ElicitationDialog 经此接通 /approval 与 /question。
    async respondApproval(requestId, id, allow, feedback) {
      const response = await requestLocal("approval", {requestId, id, allow, ...(feedback ? {feedback} : {})});
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.error?.message ?? "操作已过期");
      }
    },
    async respondQuestion(requestId, id, answers, cancelled) {
      await localValue("question", {requestId, id, answers, ...(cancelled ? {cancelled: true} : {})});
    },
  };
  const projects = createNatsumProjects(localValue, refreshProjects);
  const projectService: NatsumProjectService = {
    ...projects,
    deleteProject: async (id:string, hostId?:string) => {
      const project=(await projects.readProjects({includeDeleted:true})).find(item=>item.id===id && item.hostId===(hostId||"local"));
      await projects.deleteProject(id,hostId);
      if (project?.roots.some(item=>item.rootPath===root) && info.defaultRoot && info.defaultRoot!==root)
        window.dispatchEvent(new CustomEvent("natsum:workspace-removed",{detail:{root:info.defaultRoot}}));
    },
    prepareSession: async (params?: Parameters<typeof projects.prepareSession>[0]) => {
      if (params?.projectId) return projects.prepareSession(params);
      // Natsum 的普通新建沿用当前已授权目录，不分配一个尚未登记的 Gloom CLI 草稿目录。
      const project = (await projects.readProjects()).find(item => item.roots.some(item => item.rootPath === root));
      return project ? projects.prepareSession({projectId:project.id}) : {workspacePath:root,projectId:null,additionalDirectories:[]};
    },
    readTree: async (params?: Parameters<typeof projects.readTree>[0]) => {
      await listing;
      const tree = await projects.readTree(params);
      const project = (await projects.readProjects({includeDeleted:true})).find(item => item.hostId === "local" && item.roots.some(item => item.rootPath === root));
      const projectId = (id:string) => tree.tasks.find(item => item.taskId === id && item.workspacePath === root)?.projectId ?? project?.id ?? null;
      const archived = [...saved.values()].filter(s => !s.deleted && !sessions.has(s.id)).map(s => ({
        taskId: s.id, traceId: s.id, title: s.title, workspacePath: root, createdAt: s.createdAt, updatedAt: s.updatedAt,
        mode: "default" as const, projectId: projectId(s.id), hostId: "local", archived: !!s.archived, pinned: !!s.pinned, unreadAt:s.unreadAt,
      }));
      const live = [...sessions.values()].filter(s=>!saved.get(s.id)?.deleted&&(s.turns.length||saved.has(s.id))).map(s => {
      const first = s.turns[0], last = s.turns.at(-1);
      const meta=saved.get(s.id);
      return { taskId: s.id, traceId: s.id, title: meta?.title ?? first?.text.slice(0, 80) ?? s.id, workspacePath: root,
        createdAt: meta?.createdAt ?? first!.started, updatedAt: last?.ended ?? last?.started ?? meta!.updatedAt, mode: "default" as const, model: last?.model,
        thoughtLevel: last?.effort, projectId: projectId(s.id), hostId: "local", archived: !!meta?.archived, pinned: !!meta?.pinned, unreadAt:meta?.unreadAt };
      });
      const overlay = [...live, ...archived];
      return {...tree, tasks: [...tree.tasks.filter(item => !overlay.some(local => local.taskId === item.taskId && local.workspacePath === item.workspacePath)), ...overlay].sort((a,b) => b.updatedAt - a.updatedAt)};
    },
  };
  type SearchSummary = Summary & {searchSnippet?: string; searchSnippets?: string[]};
  const liveSearch = (session: Session, query: string): SearchSummary | undefined => {
    const first = session.turns[0], last = session.turns.at(-1);
    if (!first || !last) return undefined;
    const meta=saved.get(session.id);
    if(meta?.deleted || removed.has(session.id))return undefined;
    const title = meta?.title ?? first.text.slice(0, 80), needle = query.trim().toLocaleLowerCase();
    let matched = !needle || title.toLocaleLowerCase().includes(needle);
    const searchSnippets: string[] = [];
    if (needle) for (const turn of session.turns) for (const body of [turn.text, turn.answer]) {
      const index = body.toLocaleLowerCase().indexOf(needle);
      if (index < 0) continue;
      matched = true;
      if (searchSnippets.length < 4) {
        const start = Math.max(0, index - 45), end = Math.min(body.length, index + needle.length + 75);
        const snippet = `${start ? "..." : ""}${body.slice(start, end).replace(/\s+/g, " ").trim()}${end < body.length ? "..." : ""}`;
        if (snippet && !searchSnippets.includes(snippet)) searchSnippets.push(snippet);
      }
    }
    if (!matched) return undefined;
    return {...meta,id: session.id, title, createdAt: first.started, updatedAt: last.ended ?? last.started,
      turnCount: session.turns.length, ...(searchSnippets.length ? {searchSnippet: searchSnippets[0], searchSnippets} : {})};
  };
  function sharedSessions(): Summary[] {
    const summaries = new Map(saved);
    for (const session of sessions.values()) {
      const summary = liveSearch(session, "");
      if (summary) summaries.set(session.id, summary);
    }
    return [...summaries.values()].filter(row=>!row.deleted).sort((a,b)=>b.updatedAt-a.updatedAt || a.id.localeCompare(b.id));
  }
  async function searchSharedSessions(search: string): Promise<SearchSummary[]> {
      const matched = new Map<string, SearchSummary>();
      if (info.historyEnabled) {
        for (let offset = 0; ; offset += 200) {
          const page = await localValue<{sessions: SearchSummary[]; hasMore: boolean}>("history", {op: "search", query: search, limit: 200, offset});
          for (const summary of page.sessions) {const meta=saved.get(summary.id);if(!meta?.deleted && !removed.has(summary.id))matched.set(summary.id,{...summary,...meta});}
          if (!page.hasMore) break;
        }
      }
      // A loaded session can contain new or unsaved turns. Its current state overrides its persisted search record.
      for (const session of sessions.values()) {
        // Native import-only hits belong to the native search owner. Empty
        // host Runs must not erase them or fabricate searchable user turns.
        if(!session.nativeRows)matched.delete(session.id);
        const summary = liveSearch(session, search);
        if (summary) matched.set(summary.id, summary);
      }
      return [...matched.values()].sort((a,b)=>b.updatedAt-a.updatedAt || a.id.localeCompare(b.id));
  }
  // This narrow adapter is used only by Command Center's task hook, never installed as the global Gloom controller.
  const windowControllerService = {
    getRevision: () => taskListRevision,
    subscribe(fn: () => void) { taskListListeners.add(fn); return () => taskListListeners.delete(fn); },
    async listTaskList(query: GloomTaskListQuery): Promise<WindowHostControllerTaskListResult> {
      if (query.workspaceScopes !== "host" && !query.workspaceScopes.some(scope => scope.workspacePath === root && !scope.workspaceIdentity))
        return {items: [], total: 0, hasMore: false};
      if (query.taskIds?.length === 0)
        return {items: [], total: 0, hasMore: false};
      const search = query.search?.trim() ?? "";
      const matches = await searchSharedSessions(search);
      const allowedIds = query.taskIds ? new Set(query.taskIds) : undefined;
      const records = matches.filter(item => !item.deleted && (!allowedIds || allowedIds.has(item.id)) && (query.kind==="archived"?item.archived:query.kind==="pinned"?item.pinned:!item.archived))
        .sort((a, b) => (query.sortBy === "created" ? b.createdAt - a.createdAt : b.updatedAt - a.updatedAt) || a.id.localeCompare(b.id));
      const limit = query.limit ?? records.length;
      const tree = await projects.readTree({includeDeleted:true});
      const project = tree.projects.find(item=>item.roots.some(item=>item.rootPath===root));
      const items = records.slice(0, limit).map(item => {
        const live = sessions.get(item.id)?.turns.at(-1);
        return {taskId: item.id, traceId: item.id, title: item.title, workspacePath: root,
          createdAt: item.createdAt, updatedAt: item.updatedAt, mode: "default" as const,
          ...(live ? {model: live.model, thoughtLevel: live.effort} : {}),
          projectId: tree.tasks.find(task=>task.taskId===item.id&&task.workspacePath===root)?.projectId ?? project?.id ?? null, hostId: "local", archived: !!item.archived, pinned: !!item.pinned, unreadAt:item.unreadAt,
          sourceAvailability: "online" as const,
          liveStatus: (live?.state === "running" ? "running" : live?.state === "failed" ? "error" : "idle") as "running" | "error" | "idle",
          ...(item.searchSnippet ? {searchSnippet: item.searchSnippet, searchSnippets: item.searchSnippets} : {})};
      });
      return {items, total: records.length, hasMore: records.length > limit};
    },
  };
  return { refreshSessions:async()=>{await restoreList();await refreshCurrentHistory();}, chat, projectService, windowControllerService, modes, publish,
    sharedSessions, sharedSession, searchSharedSessions, openSharedSession:openSession,
    selectExecutor(value: string) {
      if (!active && (value === "auto" || value === "model" || info.executors?.some(e => e.ready && e.id === value))) {
        executor = value;
        publish();
      }
    },
    attach(path?: string) {
      if (!active && (!path || canAttach())) {
        selectedFile = path;
        notice = "";
        publish();
      }
    },
    getView: () => view,
    onMessage(fn: (evt: {channel: string}) => void) {
      projectListeners.add(fn); return { dispose: () => projectListeners.delete(fn) };
    },
    dispose() { disposed=true;generation++;if(runPolling)clearInterval(runPolling);if(interactionTimer)clearTimeout(interactionTimer);textFiles.clear();modes.dispose();stopSelection();active?.controller.abort();listeners.clear();projectListeners.clear();taskListListeners.clear(); },
  };
}
