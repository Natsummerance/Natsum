import type {ConversationRow, WorkflowRunState} from "@gloom/shared/gloom-protocol-v4";
import type {LocalTurn, Session, ToolEvent} from "./contract.js";
export type {Approval, Question, ToolEvent, LocalTurn, Session, SideSession, ServerRun,
  RunningSummary, Guide, LocalQueue, RunSnapshot, WorkflowRequest, Summary} from "./contract.js";

/** SSE may revise one call several times. The aggregate stays authoritative for the turn. */
export function applyTurnUsage(turn: LocalTurn, event: {
  usage?: LocalTurn["usage"]; turnUsage?: LocalTurn["usage"];
  modelCall?: NonNullable<LocalTurn["modelCalls"]>[number];
}) {
  turn.usage = event.turnUsage ?? event.usage;
  const item = event.modelCall;
  if (!item?.callId) return;
  const calls = turn.modelCalls ??= [];
  const index = calls.findIndex(call => call.callId === item.callId);
  if (index < 0) calls.push(item);
  else calls[index] = item;
}

export function isTeamCall(tool:Pick<ToolEvent,"name">){
  return ["agent","task","subagent","subagent_fork","spawn_agent","spawnagent","spawn_subagent","delegate_tasks","launch_agent"].includes(tool.name.toLowerCase());
}

/** 有引用、附件或明确来源的 /compact 是普通输入，与宿主的命令准入条件一致。 */
export function isManualCompaction(turn:LocalTurn) {
  return turn.inputKind !== "sendGoalCommand" && turn.origin !== "backgroundResult" && !turn.workflowStep && !turn.sharedContextRefs?.length && !turn.conversationQuotes?.length &&
    !turn.textAttachments?.length && !turn.selectedFile && !turn.source && /^\/compact(?:\s|$)/i.test(turn.text.trimStart());
}

// DSH 传 JSON 字符串，Claude / Codex / ACP 通常直接传对象。保持原始入参，
// 仅给 Gloom 子代理行和 Dumps 团队视图提取同一份可读描述。
export function describeTeamCall(tool: ToolEvent) {
  let value = tool.input;
  if (typeof value === "string" && value.trimStart().startsWith("{")) {
    try { value = JSON.parse(value); } catch { /* 流式参数尚未闭合 */ }
  }
  const input = value && typeof value === "object" ? value as Record<string, unknown> : {};
  const first = (...values: unknown[]) => values.find((v): v is string => typeof v === "string" && v.trim() !== "");
  return {
    role: first(tool.role, input.subagent_type, input.agent_type, input.subagentType, input.agentType, input.role, input.name, input.nickname) ?? "助理",
    task: first(tool.task, input.description, input.task, input.summary, input.message, input.prompt, tool.summary) ?? "",
  };
}
// SavedRun 只在第一次 ask 持有 launch。后续 ask 是工作流节点，不是新一轮用户输入。
// 必须能用 runId 和启动工具双向定位原生详情才收起它们；归档、部分导入和旧记录不丢行。
function workflowActors(turns: LocalTurn[], runs?: readonly WorkflowRunState[]) {
  type Group = {run: WorkflowRunState; first: LocalTurn; last: LocalTurn};
  const actors = new Map<LocalTurn, Group>();
  if (!runs?.length) return actors;
  const groups = new Map<string, Group>();
  for (const turn of turns) {
    const step = turn.workflowStep;
    if (!step?.runId) continue;
    const launch = step.launch;
    if (launch) {
      groups.delete(step.runId);
      const run = launch.runId === step.runId && launch.toolCallId &&
        runs.find(row => row.runId === step.runId && row.toolCallId === launch.toolCallId);
      if (run && Array.isArray(run.nodes) && Array.isArray(run.actors)) {
        groups.set(step.runId, {run, first: turn, last: turn});
      }
    }
    const group = groups.get(step.runId);
    if (group) {
      group.last = turn;
      actors.set(turn, group);
    }
  }
  return actors;
}

// JS 与宿主约定 UTF-16 位置。旧快照、倒退、越界或落在代理对中间的偏移均不切分。
function boundary(text: string, value?: number) {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0 || value > text.length) return;
  const left = text.charCodeAt(value - 1), right = text.charCodeAt(value);
  if (left >= 0xd800 && left <= 0xdbff && right >= 0xdc00 && right <= 0xdfff) return;
  return value;
}

function toolBoundaries(turn: LocalTurn) {
  const body = turn.answer ?? "", thoughts = turn.reasoning ?? "";
  let answer = 0, reasoning = 0, hasOffsets = false, hasThoughtOffsets = false;
  // 部分内核在最后一次调用后不再输出。终态保留最后一段实质文字作为唯一可操作答复。
  const end = turn.state === "running" ? body.length + 1 : body.trimEnd().length;
  const steps = (turn.tools ?? []).map(tool => {
    const text = boundary(body, tool.answerOffset);
    const thought = boundary(thoughts, tool.reasoningOffset);
    if (text !== undefined || thought !== undefined) hasOffsets = true;
    if (thought !== undefined) hasThoughtOffsets = true;
    const answerEnd = text !== undefined && text < end && text >= answer ? text : answer;
    const reasoningEnd = thought !== undefined && thought >= reasoning ? thought : reasoning;
    const step = {text:body.slice(answer,answerEnd), reasoning:thoughts.slice(reasoning,reasoningEnd)};
    answer = answerEnd;
    reasoning = reasoningEnd;
    return step;
  });
  return {steps,hasOffsets,hasThoughtOffsets,answer:body.slice(answer),reasoning:thoughts.slice(reasoning)};
}

// Preserve the stable row IDs consumed by Gloom's timeline, including while text is growing.
export function toGloomRows(turns: LocalTurn[], runs?: readonly WorkflowRunState[]): ConversationRow[] {
  const rows: ConversationRow[] = [];
  const workflows = workflowActors(turns, runs);
  let offset = 0;
  for (const source of turns) {
    const workflow = workflows.get(source);
    let t = source;
    if (workflow && source.workflowStep) {
      const {first, last, run} = workflow;
      // 当前调用、待批权限和文件撤销仍以发起它的真实轮为锚；已完成的内部工具在详情里检查。
      const interactive = source.state !== "completedSuccess" || source.guidedInputs?.length || source.compaction;
      const tools = interactive ? source.tools : source.tools?.filter(tool => tool.observedEdits?.length ||
        tool.state === "failed" || tool.state === "denied" || tool.state === "running");
      if (source !== last && !interactive && !tools?.length) {
        offset += 10000;
        continue;
      }
      const showResult = source === last && (source.workflowStep?.stepId === "result" ||
        (run.status === "completed" && !run.artifacts?.some(artifact => artifact.primary)));
      t = {...source, tools, text: "", reasoning: "", answer: showResult || source.state === "failed" ? toolBoundaries(source).answer : "",
        workflowStep: {...source.workflowStep, launch: source === last ? first.workflowStep?.launch : undefined}};
    }
    const base = (slot: number) => ({
      turnId: t.id, rowId: offset + slot, createdAtSeq: offset + slot,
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
    const manual=isManualCompaction(t);
    const settled = t.state !== "running";
    const background = t.origin === "backgroundResult";
    const latest = t === turns.at(-1) && settled && !manual && !t.workflowStep && !background;
    rows.push({ ...base(1), ...(totals.files ? {entityId:t.id,
      fileChanges: {...totals, ...(t.filesReverted ? {state:"reverted" as const} : {})},
      ...(settled && !t.filesReverted ? {actions:{canRewindFiles:true as const}} : {})} : {}),
      kind: "turnHeader", origin: background ? "backgroundResult" : workflowLaunch ? "workflowLaunch" : "userInput",
      ...(background && t.originMeta ? {originMeta:t.originMeta} : {}), workflowLaunch, state: t.state,
      startedAt: t.started, endedAt: t.ended, sourceCommandId: t.id,
      ...(typeof tokens === "number" ? { outputTokens: tokens } : {}),
      ...(modelMs !== undefined ? { activeMs: modelMs, modelDurationMs: modelMs } : {}),
      ...(toolMs !== undefined ? { toolDurationMs: toolMs } : {}) });
    if(!manual && !workflow && !background)rows.push({ ...base(2), kind: "userInput", origin: workflowLaunch ? "workflowLaunch" : "realUser", workflowLaunch,
      text: t.inputKind === "sendGoalCommand" && !/^\s*\/(?:goal|target)(?:\s|$)/i.test(t.text) ? "/goal " + t.text : t.text,
      sourceCommandId: t.id,
      ...(t.source ? {source:t.source} : {}), ...(t.inputOrigin ? {inputOrigin:t.inputOrigin} : {}),
      ...(t.conversationQuotes?.length ? {conversationQuotes:t.conversationQuotes} : {}),
      entityId:t.id, ...(latest ? {actions:{canEdit:true as const,editDisposition:"rewind" as const}} : {}),
      ...(t.textAttachments?.length ? {attachments:t.textAttachments.map(({text: _content,dataBase64:_bytes,mediaType:_media,...ref})=>ref)} : {}) });
    const tools = t.tools ?? [];
    // 工作流父卡已从原始 actor 取过最终正文，不能再按过滤后的工具列表截第二次。
    const parts = !workflow && tools.length ? toolBoundaries(t) : undefined;
    const answer = parts?.answer ?? t.answer;
    const {afterToolCount, ...compact}: Partial<NonNullable<LocalTurn["compaction"]>> = t.compaction ?? {};
    const markerPosition = manual ? 0 : Math.min(tools.length, Math.max(0, Math.floor(afterToolCount ?? 0)));
    const addMarker = (slot: number) => {
      const terminal = ({running:"running",completedSuccess:"success",completedInterrupted:"cancelled",failed:"failed"} as const)[t.state];
      // 终态 noop / failed 由内核决定。流中断时不能永远显示 running。
      const status = compact.status && compact.status !== "running" ? compact.status : terminal;
      rows.push({...base(slot),kind:"timelineMarker",lane:"assistantWork",marker:{
        ...compact,type:"compact",origin:manual?"manual":"auto",status,
      }});
    };
    if ((manual || t.compaction) && markerPosition === 0) addMarker(manual ? 2 : 3);
    const complete = t.state === "completedSuccess";
    const reasoning = parts?.reasoning ?? t.reasoning;
    const addReasoning = (slot: number) => {
      if (reasoning) rows.push({ ...base(slot), kind: "reasoning", text: reasoning, assistantResponseId: t.id,
        state: t.state === "running" && !answer ? "streaming" : answer || complete ? "complete" : "interrupted" });
    };
    if (!parts?.hasThoughtOffsets) addReasoning(4);
    // 只有内核已接纳的引导输入进入当前轮。队列降级和重复到达的 SSE 回执不产生第二个气泡。
    const guides = new Map<number, NonNullable<LocalTurn["guidedInputs"]>>();
    const seen = new Set<string>();
    for (const input of t.guidedInputs ?? []) {
      if (input.delivery !== "guide" || !input.inputId || seen.has(input.inputId)) continue;
      seen.add(input.inputId);
      const position = Math.max(0, Math.min(tools.length, Math.floor(input.afterToolCount ?? tools.length)));
      const group = guides.get(position) ?? [];
      group.push(input);
      guides.set(position, group);
    }
    let cursor = parts?.hasThoughtOffsets ? 4 : 5;
    function addGuides(position: number) {
      for (const input of guides.get(position) ?? []) {
        rows.push({...base(cursor++),kind:"userInput",origin:"realUser",
          text:input.text,guided:true,inputOrigin:input.inputOrigin,createdAt:input.timestamp,
          entityId:input.inputId,sourceCommandId:input.inputId});
      }
    }
    addGuides(0);
    // 每个工具预留子代理和压缩位置，流中插入状态时保留原生折叠与选区对应的行号。
    for (const [index, tool] of tools.entries()) {
      const responseId = parts?.hasOffsets ? t.id + "/tool/" + tool.id : t.id;
      if (parts?.hasOffsets) {
        const step = parts.steps[index];
        if (step?.reasoning.trim()) rows.push({...base(cursor),kind:"reasoning",text:step.reasoning,
          assistantResponseId:responseId,state:"complete"});
        if (step?.text.trim()) rows.push({...base(cursor+1),kind:"assistantText",text:step.text,
          assistantResponseId:responseId,model:t.model,state:"complete"});
        // 无论是并行工具还是流式续写，均按工具位置预留固定槽位。
        cursor += 2;
      }
      const slot = cursor;
      cursor += 3;
      // 导入的原生记录可能只有结构化 input，没有摘要和独立的工具时钟。
      const started=Number.isFinite(tool.started)?tool.started:t.started;
      const inputText=typeof tool.summary==="string"?tool.summary:typeof tool.input==="string"?tool.input:"";
      const failed = tool.state === "denied" || tool.state === "failed";
      // 子代理工具调用按内核命名不同：agents.py 桥与 DSH 发 subagent，
      // zcode（Claude 系 Task 工具）发 Agent。两者都要合成子代理卡片。
      const subagent = isTeamCall(tool) ? describeTeamCall(tool) : undefined;
      const plan = ["ExitPlanMode","plan_exit","exit_plan_mode","exit_plan"].includes(tool.name);
      // 同一调用在父任务流里也会收到。子计划仅在子会话内交付，不覆盖主任务计划。
      if (plan && (tool.childSessionId || tool.parentToolUseId || tool.parentAgentId)) {
        if (t.compaction && markerPosition === index + 1) addMarker(slot + 2);
        addGuides(index + 1);
        continue;
      }
      let input = tool.input;
      if (plan && typeof input === "string" && input.trimStart().startsWith("{")) {
        try { input = JSON.parse(input); } catch { /* 仍在接收参数 */ }
      }
      rows.push({...base(slot), createdAt: started, kind: "toolCall", assistantResponseId: responseId,
        toolCallId: tool.id, toolName: plan ? "ExitPlanMode" : tool.name, startedAt: started,
        ...(tool.ended !== undefined ? {endedAt: tool.ended} : {}),
        // 子代理行携带角色与任务描述：原生 Agent 卡片用 description/subagent_type 渲染标题。
        ...(subagent && tool.input === undefined ? {input: {description: subagent.task, subagent_type: subagent.role}}
            : input !== undefined ? {input} : {}),
        status: failed ? "error" : tool.state === "succeeded" ? "success" : tool.state === "cancelled" ? "cancelled" : "running",
        inputText, ...(tool.result ? {output: {text: tool.result}} : {}),
        ...(failed ? {error: {code: tool.state, message: tool.result || "未完成工具操作"}} : {})});
      if (subagent) {
        // 原生 subagent 行：与上面的 Agent 工具行按 parentToolCallId 配对，
        // buildAssistantWorkRenderItems 会把这对行合成为 ConversationAgentToolCallRow 子代理卡片。
        rows.push({...base(slot + 1), createdAt: started, kind: "subagent",
          parentToolCallId: tool.id, subagentType: subagent.role,
          ...(tool.childSessionId ? {childSessionId:tool.childSessionId} : {}),
          status: tool.state === "succeeded" ? "success" : tool.state === "failed" ? "failed"
            : tool.state === "cancelled" || tool.state === "denied" ? "cancelled" : "running",
          summaryText: subagent.task, startedAt: started,
          ...(tool.ended !== undefined ? {endedAt: tool.ended} : {})});
      }
      if (t.compaction && markerPosition === index + 1) addMarker(slot + 2);
      addGuides(index + 1);
    }
    const receipt=manual&&/^(?:Pi|Codex|Loop|OpenCode|Claude Code|ZCode|DSH)\s*原生上下文压缩已完成。?$/.test(t.answer.trim());
    if (parts?.hasThoughtOffsets) addReasoning(cursor++);
    const tail = Math.max(9999, cursor);
    if (answer&&!receipt) rows.push({ ...base(tail), kind: "assistantText", text: answer, model: t.model,
      entityId: t.id, actions:{canFork:true,...(latest ? {canRetry:true as const} : {})}, assistantResponseId: t.id, state: complete ? "complete" : t.state === "running" ? "streaming" : t.state === "failed" ? "failed" : "interrupted" });
    offset += tail + 1;
  }
  return rows;
}

// 重新读取父会话目录时只更新已结算历史，保留当前订阅正在写入的轮次及其对象身份。
export function mergeSession(previous: Session | undefined, loaded: Session, active?: LocalTurn) {
  if (!previous) return loaded;
  const live=previous.turns.filter(turn=>turn===active||(turn.state==='running'&&!loaded.turns.some(item=>item.id===turn.id)));
  const superseded=new Set(live.map(t=>(t as LocalTurn&{replacesTurnId?:string}).replacesTurnId).filter(Boolean));
  const turns=loaded.turns.filter(t=>!superseded.has(t.id)).map(turn=>live.find(item=>item.id===turn.id)??turn);
  for(const turn of live)if(!turns.some(item=>item.id===turn.id))turns.push(turn);
  return Object.assign(previous,loaded,{turns,selectionSideSessions:loaded.selectionSideSessions});
}

export function sessionRows(session:Session,runs?: readonly WorkflowRunState[]):ConversationRow[]{
  if(!Array.isArray(session.nativeRows))return toGloomRows(session.turns,runs);
  const covered=new Set((session.nativeLedger??session.nativeImport)?.coveredRequestIds??[]);
  const extra=toGloomRows(session.turns.filter(turn=>!covered.has(turn.id)),runs);
  // Native row/turn IDs are ledger identities, never guessed request IDs.
  // Allocate only the host projection after the original native numeric namespace.
  const idOffset=session.nativeRows.reduce((max,row)=>Math.max(max,row.rowId),0);
  const seqOffset=session.nativeRows.reduce((max,row)=>Math.max(max,row.createdAtSeq),0);
  return [...session.nativeRows,...extra.map(row=>({...row,rowId:row.rowId+idOffset,createdAtSeq:row.createdAtSeq+seqOffset}))];
}
export {interactionQueue} from "./interactions.js";
export {admitRunMode, guide, reconnectableEvents, syncSessionRuns, syncRunStream, writesFiles, stopRun, type ActiveRun} from "./run-stream.js";
export {sessionActivity} from "./session-activity.js";
export {workspaceReview} from "./workspace-review.js";
