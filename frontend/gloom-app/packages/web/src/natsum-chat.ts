import type { NatsumTaskList } from "../../ui/src/NatsumIntegration.js";
type GloomTaskListQuery = Parameters<NatsumTaskList["listTaskList"]>[0];
type WindowHostControllerTaskListResult = Awaited<ReturnType<NatsumTaskList["listTaskList"]>>;
import { createTextAttachments, inputWithAttachments, type TextAttachment } from "./natsum-text-attachments.js";
import { createModes } from "./natsum-modes.js";
import type { WorkspaceInfo } from "./natsum-files.js";
import type { LocalConversation, LocalSnapshot } from "../../ui/src/v4/NatsumConversation.js";
import type { ConversationRow } from "@gloom/shared/gloom-protocol-v4";
import type { createNatsumModelService } from "./natsum-model-service.js";

export type ToolEvent = {
  id: string; name: string; summary: string; started: number; ended?: number; result?: string;
  state: "running" | "succeeded" | "failed" | "denied" | "cancelled";
  parent?: string; step?: number; depth?: number; executor?: string; model?: string;
  role?: string; task?: string;
};
export type Approval = {requestId: string; id: string; callId: string; name: string; summary: string; preview: string};
type WorkflowStep = { runId: string; name: string; actor: string; stepId: string };
export interface LocalTurn {
  textAttachments?: TextAttachment[];
  workflowStep?: WorkflowStep;
  tools?: ToolEvent[];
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
}
type Session = { id: string; turns: LocalTurn[] };
type WorkflowRequest = {
  workflowStep?: WorkflowStep;
  messages: readonly {role: "user" | "assistant" | "system"; content: string}[];
  model:string; provider:string; effort?:string; executor:string;
};
const makeSession = (): Session => ({ id: crypto.randomUUID(), turns: [] });
const endpoint = "/natsum-files/v1/natsum/";
export function requestLocal(action: string, params: object, signal?: AbortSignal) {
  const values = params as {op?: string; value?: unknown; patch?: Record<string,unknown>};
  const explicit = ["gloom", "services", "site", "kernels", "workflow", "terminal", "mcp", "approval"].includes(action) || (action === "modes" && values.op==="permission" && values.value==="danger-full-access")
    || (action === "settings" && values.patch?.defaultPermission==="danger-full-access");
  return fetch(endpoint + action, {
    method: "POST", credentials: action==="site" ? "same-origin" : "omit", redirect: "error", cache: "no-store",
    headers: { "Content-Type": "application/json", ...(explicit ? {"X-Natsum-Intent":"1"} : {}) }, body: JSON.stringify(params), signal,
  });
}

// Preserve the stable row IDs consumed by Gloom's timeline, including while text is growing.
export function toGloomRows(turns: LocalTurn[]): ConversationRow[] {
  const rows: ConversationRow[] = [];
  for (const [index, t] of turns.entries()) {
    const base = (slot: number) => ({
      turnId: t.id, rowId: 10000 * index + slot, createdAtSeq: 10000 * index + slot,
      createdAt: slot > 2 ? t.firstToken ?? t.started : t.started,
    });
    const tokens = t.usage?.completion_tokens;
    rows.push({ ...base(1), kind: "turnHeader", origin: "userInput", state: t.state,
      startedAt: t.started, endedAt: t.ended, sourceCommandId: t.id,
      ...(typeof tokens === "number" ? { outputTokens: tokens } : {}) });
    rows.push({ ...base(2), kind: "userInput", origin: "realUser", text: t.text, sourceCommandId: t.id,
      ...(t.textAttachments?.length ? {attachments:t.textAttachments.map(({text: _content,...ref})=>ref)} : {}) });
    const complete = t.state === "completedSuccess";
    if (t.reasoning) rows.push({ ...base(3), kind: "reasoning", text: t.reasoning, assistantResponseId: t.id,
      state: t.state === "running" && !t.answer ? "streaming" : t.answer || complete ? "complete" : "interrupted" });
    for (const [i, tool] of (t.tools ?? []).entries()) {
      const failed = tool.state === "denied" || tool.state === "failed";
      rows.push({...base(i + 4), createdAt: tool.started, kind: "toolCall", assistantResponseId: t.id,
        toolCallId: tool.id, toolName: tool.name, startedAt: tool.started,
        ...(tool.ended !== undefined ? {endedAt: tool.ended} : {}),
        status: failed ? "error" : tool.state === "succeeded" ? "success" : tool.state === "cancelled" ? "cancelled" : "running",
        inputText: tool.summary, ...(tool.result ? {output: {text: tool.result}} : {}),
        ...(failed ? {error: {code: tool.state, message: tool.result || "未完成工具操作"}} : {})});
    }
    if (t.answer) rows.push({ ...base(9999), kind: "assistantText", text: t.answer, model: t.model,
      assistantResponseId: t.id, state: complete ? "complete" : t.state === "running" ? "streaming" : t.state === "failed" ? "failed" : "interrupted" });
  }
  return rows;
}

async function* readEvents(response: Response) {
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.error?.message ?? "推理服务不可用，HTTP " + response.status);
  }
  if (!response.body) throw new Error("模型未返回响应流");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      pending += value ?? "";
      const lines = pending.split("\n");
      pending = lines.pop()!;
      for (const line of lines) if (line.trim()) yield JSON.parse(line);
      if (done) break;
    }
    if (pending.trim()) yield JSON.parse(pending);
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export async function localValue<T>(action: string, params: object): Promise<T> {
  const response = await requestLocal(action, params, AbortSignal.timeout(15000));
  const body = await response.json();
  if (!response.ok || !("value" in body)) throw new Error(body?.error?.message ?? "本机服务返回无效响应");
  return body.value;
}

export type Summary = {id: string; title: string; createdAt: number; updatedAt: number; turnCount: number; archived?:boolean;pinned?:boolean;deleted?:boolean;unreadAt?:number};
export function createChat(info: WorkspaceInfo, models: ReturnType<typeof createNatsumModelService>) {
  const root = info.root;
  const saved = new Map<string, Summary>();
  const removed = new Set<string>();
  let executor = "auto";
  let opening = false;
  let generation = 0;
  let selectedFile: string | undefined;
  let approval: Approval | undefined;
  let fileRevision = 0;
  const canAttach = (): boolean => ["read-only", "workspace-write", "danger-full-access"].includes(modes.adapter.getSnapshot().permissions?.currentValue ?? "");
  const sessions = new Map<string, Session>();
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
      return {bytes:new TextEncoder().encode(file.text),mediaType:file.mime};
    },
  };
  let notice = "";
  let active: { controller: AbortController; turn: LocalTurn } | undefined;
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
    return { sessionId: current.id, mode, executor, selectedFile, approval, fileRevision, turns: [...current.turns], rows: toGloomRows(current.turns),
      ready: models.canSend() && !active && !opening && (!info.modesEnabled || (mode.connected && !mode.locked)), phase,
      notice: notice || mode.error || last?.error || (selectedFile ? "已附加 " + selectedFile.split("/").pop() : undefined) };
  }
  let view = snapshot();
  function publish() {
    view = snapshot();
    for (const fn of listeners) fn();
  }
  const stopSelection = models.subscribeSelection(publish);
  if (info.modesEnabled) void modes.bind(current.id);
  async function restoreList() {
    if (!info.historyEnabled) return;
    try {
      saved.clear();
      for (let offset = 0; ; offset += 200) {
        const { sessions: page } = await localValue<{sessions: Summary[]}>("history", {op: "list", limit: 200, offset});
        for (const summary of page) saved.set(summary.id, summary);
        if (page.length < 200) break;
      }
      const metadata=await localValue<{taskId:string;title:string;archived?:boolean;pinned?:boolean;deleted?:boolean;unreadAt?:number}[]>("gloom",{service:"tasks",method:"listTaskMetas"});
      removed.clear();
      for(const {taskId,...meta} of metadata){const prior=saved.get(taskId);if(prior)saved.set(taskId,{...prior,...meta});}
      for(const meta of metadata)if(meta.deleted){removed.add(meta.taskId);sessions.delete(meta.taskId);}
      if(removed.has(current.id) && !active){current=makeSession();if(info.modesEnabled)await modes.bind(current.id);}
      refreshProjects();
      publish();
    } catch { notice = "无法读取本机历史记录"; publish(); }
  }
  const listing = restoreList();
  async function sharedSession(id: string): Promise<Session | undefined> {
    if (id === current.id) return current;
    const memory = sessions.get(id);
    if (memory || !info.historyEnabled) return memory;
    await listing;
    if (!saved.has(id)) return undefined;
    const loaded = await localValue<Session>("history", {op:"load", sessionId:id});
    if (loaded.id !== id || !Array.isArray(loaded.turns)) throw new Error("历史会话无效");
    if (!sessions.has(id)) sessions.set(id, loaded);
    return sessions.get(id);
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
      if (last) executor = draft?.executor ?? last.requestedExecutor ?? "auto";
      selectedFile = undefined;
      notice = "";
      if (info.modesEnabled) await modes.bind(current.id);
      return version===generation;
    } catch (error) {
      if (version === generation) notice = error instanceof Error ? error.message : "会话打开失败";
      return false;
    } finally {
      if (version === generation) { opening = false; publish(); }
    }
  }
  async function execute(session: Session, turn: LocalTurn, controller: AbortController, workflow: boolean, roleHistory?: WorkflowRequest["messages"]) {
    const messages = roleHistory ? roleHistory.map(message=>({...message})) : session.turns.filter(t => t.state === "completedSuccess").flatMap(t => [
      { role: "user", content: inputWithAttachments(t) }, { role: "assistant", content: t.answer },
    ]);
    if (!roleHistory) messages.push({ role: "user", content: inputWithAttachments(turn) });
    try {
      const response = await requestLocal("chat", { provider: turn.provider, model: turn.model, effort: turn.effort, executor:turn.requestedExecutor, task: workflow ? "workflow" : "chat",
        ...(info.modesEnabled ? { sessionId: session.id, modeRevision: modes.adapter.getSnapshot().revision } : {}),
        ...(turn.selectedFile ? {selectedFile: turn.selectedFile} : {}),
        messages, requestId: turn.id }, controller.signal);
      turn.executor = response.headers.get("X-Natsum-Executor") ?? undefined;
      for await (const event of readEvents(response)) {
        if (event.kind === "heartbeat") continue;
        if (event.kind === "tool") {
          turn.tools ??= [];
          const i = turn.tools.findIndex(t => t.id === event.id);
          if (i < 0) turn.tools.push(event);
          else turn.tools[i] = event;
          if (event.state === "succeeded" && ["write_file","edit_file","make_directory"].includes(event.name)) fileRevision++;
        }
        if (event.kind === "approval" && event.requestId === turn.id) approval = event;
        if (event.kind === "approval_end" && approval?.id === event.id) approval = undefined;
        if (event.kind === "error") throw new Error(event.message || "推理失败");
        if (event.kind === "done") {
          if (!turn.answer) throw new Error("模型结束时没有返回正文");
          turn.state = "completedSuccess";
          break;
        }
        if (event.kind === "usage") turn.usage = event.usage;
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
      turn.state = controller.signal.aborted ? "completedInterrupted" : "failed";
      turn.error = controller.signal.aborted ? "已停止接收，服务端计算状态待确认" : String(error instanceof Error ? error.message : error);
    } finally {
      approval = undefined;
      turn.ended = Date.now();
      for (const tool of turn.tools ?? []) {
        if (tool.state === "running") { tool.state = "cancelled"; tool.ended = turn.ended; }
      }
      if (info.historyEnabled) {
        try {
          await localValue("history", { op: "append", sessionId: session.id, turn, expectedTurnCount: session.turns.length - 1 });
        } catch (error) {
          notice = "本轮暂未保存 · " + (error instanceof Error ? error.message : "请检查历史服务");
        }
      }
      if (active?.turn === turn) active = undefined;
      modes.lock(false);
      publish();
      refreshProjects();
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
    getSnapshot: () => view,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    select(id) { void openSession(id); },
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
      if (!selected || !view.ready) return "blocked";
      if (!text.trim() && !options?.attachments?.length && !options?.conversationQuotes?.length) return "blocked";
      if (options?.sharedContextRefs?.length) {
        notice = "请移除当前通路不支持的共享引用，或改用会话选区";
        publish();
        return "blocked";
      }
      const sessionId = current.id;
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
  };
  const opened = Date.now();
  const project = { id: "local:" + root, name: root.split("/").pop() || root, hostId: "local", position: 0,
    nameOverridden: false, pinned: false, deleted: false, createdAt: opened, updatedAt: opened,
    primaryRootStatus: "available", roots: [{ rootPath: root, position: 0, isPrimary: true }] };
  const projectService = {
    readProjects: async () => [project],
    readTree: async () => {
      await listing;
      const archived = [...saved.values()].filter(s => !s.deleted && !sessions.has(s.id)).map(s => ({
        taskId: s.id, traceId: s.id, title: s.title, workspacePath: root, createdAt: s.createdAt, updatedAt: s.updatedAt,
        mode: "default", projectId: project.id, hostId: "local", archived: !!s.archived, pinned: !!s.pinned, unreadAt:s.unreadAt,
      }));
      const live = [...sessions.values()].filter(s=>!saved.get(s.id)?.deleted).map(s => {
      const first = s.turns[0]!, last = s.turns.at(-1)!;
      const meta=saved.get(s.id);
      return { taskId: s.id, traceId: s.id, title: meta?.title ?? first.text.slice(0, 80), workspacePath: root,
        createdAt: first.started, updatedAt: last.ended ?? last.started, mode: "default", model: last.model,
        thoughtLevel: last.effort, projectId: project.id, hostId: "local", archived: !!meta?.archived, pinned: !!meta?.pinned, unreadAt:meta?.unreadAt };
      });
      return {projects: [project], tasks: [...live, ...archived].sort((a,b) => b.updatedAt - a.updatedAt)};
    },
    prepareSession: async () => ({workspacePath: root, projectId: project.id, additionalDirectories: []}),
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
        matched.delete(session.id);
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
      const items = records.slice(0, limit).map(item => {
        const live = sessions.get(item.id)?.turns.at(-1);
        return {taskId: item.id, traceId: item.id, title: item.title, workspacePath: root,
          createdAt: item.createdAt, updatedAt: item.updatedAt, mode: "default" as const,
          ...(live ? {model: live.model, thoughtLevel: live.effort} : {}),
          projectId: project.id, hostId: "local", archived: !!item.archived, pinned: !!item.pinned, unreadAt:item.unreadAt,
          sourceAvailability: "online" as const,
          liveStatus: (live?.state === "running" ? "running" : live?.state === "failed" ? "error" : "idle") as "running" | "error" | "idle",
          ...(item.searchSnippet ? {searchSnippet: item.searchSnippet, searchSnippets: item.searchSnippets} : {})};
      });
      return {items, total: records.length, hasMore: records.length > limit};
    },
  };
  return { refreshSessions:restoreList, chat, projectService, windowControllerService, modes, publish,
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
    dispose() { generation++; textFiles.clear(); modes.dispose(); stopSelection(); chat.stop(); listeners.clear(); projectListeners.clear(); taskListListeners.clear(); },
  };
}
