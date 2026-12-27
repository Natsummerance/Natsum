import { isSessionToolName } from "@/ToolCallBlocks/session/contract.js";
import type { IntlInstance } from "@/i18n/IntlProvider.js";
import * as workflowToolNames from "@/lib/workflowToolNames.js";
import { isGloomCuaToolName } from "@/lib/cuaPermissionAction.js";
import { joinFilePath } from "@/lib/path.js";
import { readRawToolCallFileSummaries } from "@/ToolCallBlocks/fileSummaries.js";
import { readMcpToolPresentation } from "@/ToolCallBlocks/renderers/mcp.js";
import { buildReadSummary } from "@/ToolCallBlocks/renderers/read.js";
import { resolveToolCallIdentity } from "@/lib/toolIdentity.js";
import type { ConversationRow, SubagentRow, ToolCallRow } from "@gloom/shared/gloom-protocol-v4";
import { isShellToolCallAwaitingCommand } from "@/lib/exploreToolCall.js";
import {
  isConversationReasoningRowVisible,
  type ConversationReasoningVisibility,
} from "@/v4/conversationRowContext.js";
import type { AssistantWorkRow } from "@/v4/conversationTurnRenderUnits.js";
import { isAgentToolName, toolCallRowToLegacyNode } from "@/v4/toolCallRowAdapter.js";

export type ConversationAssistantWorkRenderItem =
  | { kind: "row"; key: string; row: AssistantWorkRow }
  | { kind: "agentToolCall"; key: string; row: ToolCallRow; subagentRow: SubagentRow };

const isToolCallRow = (row: AssistantWorkRow): row is ToolCallRow => row.kind === "toolCall";
const isAgentToolCallRow = (row: AssistantWorkRow): row is ToolCallRow =>
  isToolCallRow(row) && isAgentToolName(row.toolName);

function shouldDeferUnclassifiedShellToolCall(row: AssistantWorkRow): boolean {
  if (!isToolCallRow(row) || (row.status !== "inputStreaming" && row.status !== "running")) {
    return false;
  }
  const legacyNode = toolCallRowToLegacyNode(row);
  return isShellToolCallAwaitingCommand({
    kind: legacyNode.toolCall.kind,
    input: legacyNode.toolCall.input,
  });
}

/**
 * Agent 工具行 ↔ subagent 行必须按 parentToolCallId 精确配对。
 *
 * 同一轮并发 Agent 工具的 tool call 行按模型输出顺序出现，但 SubagentSpawned
 * 事件按异步调度顺序到达；旧 FIFO 会把一个 Agent 的标题与另一个 childSessionId 拼在一起。
 * 仅对缺少新字段的历史数据保留“同 turn 唯一剩余一对”的无歧义兼容。
 */
function pairSubagentRows(rows: readonly AssistantWorkRow[]): {
  subagentByAgentToolRowId: Map<number, SubagentRow>;
  claimedSubagentRowIds: Set<number>;
} {
  const subagentByAgentToolRowId = new Map<number, SubagentRow>();
  const claimedSubagentRowIds = new Set<number>();
  const agentToolByTurnAndCallId = new Map<string, ToolCallRow>();
  const agentToolRows: ToolCallRow[] = [];
  const subagentRows: SubagentRow[] = [];
  const legacySubagentRows: SubagentRow[] = [];

  for (const row of rows) {
    if (isAgentToolCallRow(row)) {
      agentToolRows.push(row);
      agentToolByTurnAndCallId.set(`${row.turnId}\0${row.toolCallId}`, row);
    } else if (row.kind === "subagent") {
      subagentRows.push(row);
    }
  }
  for (const row of subagentRows) {
    if (!row.parentToolCallId) {
      legacySubagentRows.push(row);
      continue;
    }
    const host = agentToolByTurnAndCallId.get(`${row.turnId}\0${row.parentToolCallId}`);
    if (host && host.turnId === row.turnId && !subagentByAgentToolRowId.has(host.rowId)) {
      subagentByAgentToolRowId.set(host.rowId, row);
      claimedSubagentRowIds.add(row.rowId);
    }
  }

  const remainingAgentToolsByTurn = new Map<string, ToolCallRow[]>();
  for (const row of agentToolRows) {
    if (subagentByAgentToolRowId.has(row.rowId)) continue;
    const turnRows = remainingAgentToolsByTurn.get(row.turnId);
    if (turnRows) {
      turnRows.push(row);
    } else {
      remainingAgentToolsByTurn.set(row.turnId, [row]);
    }
  }
  const legacySubagentsByTurn = new Map<string, SubagentRow[]>();
  for (const row of legacySubagentRows) {
    const turnRows = legacySubagentsByTurn.get(row.turnId);
    if (turnRows) {
      turnRows.push(row);
    } else {
      legacySubagentsByTurn.set(row.turnId, [row]);
    }
  }
  for (const [turnId, subagentRows] of legacySubagentsByTurn) {
    const toolRows = remainingAgentToolsByTurn.get(turnId);
    if (toolRows?.length !== 1 || subagentRows.length !== 1) continue;
    const host = toolRows[0];
    const subagent = subagentRows[0];
    if (!host || !subagent) continue;
    subagentByAgentToolRowId.set(host.rowId, subagent);
    claimedSubagentRowIds.add(subagent.rowId);
  }

  return { subagentByAgentToolRowId, claimedSubagentRowIds };
}

export function buildAssistantWorkRenderItems(
  rows: readonly AssistantWorkRow[],
  reasoningVisibility: ConversationReasoningVisibility & { messageStreamShowTodos?: boolean },
): ConversationAssistantWorkRenderItem[] {
  const visibleRows = rows.filter(
    (row) =>
      (row.kind !== "reasoning" ||
        ((row.state !== "streaming" || row.text.length > 0) &&
          isConversationReasoningRowVisible(row.rowId, reasoningVisibility))) &&
      (row.kind !== "toolCall" ||
        reasoningVisibility.messageStreamShowTodos === true ||
        resolveToolCallIdentity(toolCallRowToLegacyNode(row).toolCall).family !== "todo") &&
      !shouldDeferUnclassifiedShellToolCall(row),
  );
  const { subagentByAgentToolRowId, claimedSubagentRowIds } = pairSubagentRows(visibleRows);
  const items: ConversationAssistantWorkRenderItem[] = [];
  for (const row of visibleRows) {
    if (row.kind === "subagent" && claimedSubagentRowIds.has(row.rowId)) continue;
    const subagentRow = isToolCallRow(row) ? subagentByAgentToolRowId.get(row.rowId) : undefined;
    if (isToolCallRow(row) && subagentRow) {
      items.push({ kind: "agentToolCall", key: `agent:${row.rowId}`, row, subagentRow });
    } else {
      items.push({ kind: "row", key: `row:${row.rowId}`, row });
    }
  }
  return items;
}

type AssistantSummaryToolCategory = "explore" | "run" | "change" | "session" | null;
// 流式尾行更新时，分组、统计和图标曾反复适配并分类所有历史工具。
// 工具行不可变，按对象复用派生结果；新行对象重新计算，旧行释放后不被缓存保留。
const summaryCategoryByRow = new WeakMap<ToolCallRow, AssistantSummaryToolCategory>();

export function getAssistantSummaryToolCategory(
  row: AssistantWorkRow,
): AssistantSummaryToolCategory {
  if (row.kind !== "toolCall" || row.status === "pendingApproval") return null;
  const cached = summaryCategoryByRow.get(row);
  if (cached !== undefined) return cached;
  const category = resolveAssistantSummaryToolCategory(row);
  summaryCategoryByRow.set(row, category);
  return category;
}

function resolveAssistantSummaryToolCategory(row: ToolCallRow): AssistantSummaryToolCategory {
  const display = row.output?.display ?? row.display;
  // 插件卡片有自己的交互与固定规则，不能被相邻的普通 MCP 调用收进统计。
  if (display?.kind === "mcp_tool" && (display.ui || display.unavailable)) return null;
  const toolCallNode = toolCallRowToLegacyNode(row);
  const { toolCall: tool } = toolCallNode;
  // 复用专用 renderer 的名字判定，避免 snake_case workflow 被通用 list/search 归类吞掉。
  if (Object.values(workflowToolNames).some((matches) => matches(tool))) return null;
  // 会话工具保留独立类别以维持代表图标优先级，统计时按调用次数合入执行数量。
  if (isSessionToolName(tool.toolName ?? tool.kind)) return "session";
  const family = resolveToolCallIdentity(tool).family;
  if (["file-read", "search", "web-fetch", "explore"].includes(family)) return "explore";
  if (
    family === "shell" ||
    family === "node-repl" ||
    [tool.toolName, tool.kind].some(isGloomCuaToolName)
  )
    return "run";
  if (family === "file-write") return "change";
  // 旧正则丢掉带点号或连字符的服务以及只有 display 的 MCP，导致同一批工具被拆散。
  // 与原生卡片共用展示身份，仍保留原始调用行和各自的详情。
  const mcp = readMcpToolPresentation({ toolCallNode });
  if (mcp) {
    return /search|web|fetch|query|browse|crawl/i.test(mcp.toolName) ? "explore" : "run";
  }
  if (family === "session-context") return "explore";
  // 第三方内核的普通调用可能没有 Gloom 工具族。只收纳无专用载荷的执行行，
  // 问答、切换模式、计划、工作流及智能体仍由各自的交互组件独立呈现。
  if (family === "unknown" && !display && tool.toolName &&
      !/^(?:ask|question|request_user_input|enter_?plan_?mode|switch_?mode|plan_?enter)$/i.test(tool.toolName)) {
    return "run";
  }
  return null;
}

export function needsToolAttention(row: AssistantWorkRow): boolean {
  if (row.kind !== "toolCall") return false;
  const display = row.output?.display ?? row.display;
  return row.status === "pendingApproval" || row.status === "error" ||
    (display?.kind === "mcp_tool" && (display.ui?.isError === true || !!display.unavailable));
}

/** 正文、Workflow、Subagent 与未归类工具是边界；不重新拼接真实工具关系。 */
export function groupConsecutiveAssistantSummaries(
  items: readonly ConversationAssistantWorkRenderItem[],
) {
  const groups: { key: string; items: ConversationAssistantWorkRenderItem[] }[] = [];
  let current: (typeof groups)[number] | undefined;
  for (const item of items) {
    const summary =
      item.kind !== "agentToolCall" &&
      (item.row.kind === "reasoning" || getAssistantSummaryToolCategory(item.row) !== null);
    if (!summary) {
      groups.push({ key: item.key, items: [item] });
      current = undefined;
      continue;
    }
    if (!current) {
      current = { key: item.key, items: [] };
      groups.push(current);
    }
    current.items.push(item);
  }
  return groups;
}

// 工具行不可变；过去只缓存路径，文件列表仍在每次渲染重建 diff。两处共用完整摘要缓存。
const fileSummariesByRow = new WeakMap<
  ToolCallRow,
  ReturnType<typeof readRawToolCallFileSummaries>
>();
function fileSummaries(row: ToolCallRow) {
  const cached = fileSummariesByRow.get(row);
  if (cached) return cached;
  const tool = toolCallRowToLegacyNode(row).toolCall;
  const summaries = readRawToolCallFileSummaries(tool.raw, tool);
  fileSummariesByRow.set(row, summaries);
  return summaries;
}
function changedPaths(row: ToolCallRow): readonly string[] {
  // filePath 是目录展示字段；计数使用包含文件名的原始完整 path。
  return fileSummaries(row)
    .map((file) => file.path)
    .filter(Boolean);
}

// 路径别名曾被当作不同文件；计数和列表必须共用词法去重键，不依赖宿主文件系统。
function summaryFilePath(path: string, workspacePath?: string): string {
  const joined = (workspacePath ? joinFilePath(workspacePath, path) : path).replace(/\\/g, "/");
  const root = joined.startsWith("//")
    ? (joined.match(/^\/\/[^/]+\/[^/]+/)?.[0] ?? "//")
    : (joined.match(/^[A-Za-z]:\//)?.[0] ?? (joined.startsWith("/") ? "/" : ""));
  const parts: string[] = [];
  for (const part of joined.slice(root.length).split("/")) {
    if (!part || part === ".") continue;
    if (part === ".." && parts.length && parts.at(-1) !== "..") parts.pop();
    else if (part !== ".." || !root) parts.push(part);
  }
  return root + (root && !root.endsWith("/") && parts.length ? "/" : "") + parts.join("/");
}

function incompleteAction(row: ToolCallRow, completed: boolean) {
  if (row.status === "cancelled") return "cancelled";
  if (row.status !== "pendingApproval" && needsToolAttention(row)) return "failed";
  if (completed && row.status !== "success") return "unfinished";
  return undefined;
}

function actionLabels(intl: IntlInstance, counts: Record<string, number>): string[] {
  return Object.entries(counts)
    .filter(([, count]) => count > 0)
    .map(([action, count]) =>
      intl.formatMessage(
        { id: `chat.summaryGroup.action.${action}.${count === 1 ? "one" : "other"}` },
        { count },
      ),
    );
}

/** 外层只描述这个工作段内被收起的操作。路由、文件名、命令和工具输出不参与文案。 */
export function formatAssistantHistoryActions(
  rows: readonly AssistantWorkRow[],
  intl: IntlInstance,
  workspacePath?: string,
): string {
  const counts = {
    failed: 0, cancelled: 0, unfinished: 0,
    read: 0, explore: 0, run: 0, edit: 0, call: 0,
  };
  const reads = new Set<string>();
  for (const row of rows) {
    if (row.kind !== "toolCall") continue;
    const category = getAssistantSummaryToolCategory(row);
    if (!category) continue;
    const status = incompleteAction(row, true);
    if (status) {
      counts[status]++;
      continue;
    }
    if (category === "change") {
      // 同一次补丁可以涉及多个文件。路径缺失时只知道这一次写操作。
      const paths = changedPaths(row).map((path) => summaryFilePath(path, workspacePath));
      counts.edit += new Set(paths).size || 1;
      continue;
    }
    const tool = toolCallRowToLegacyNode(row).toolCall;
    const family = resolveToolCallIdentity(tool).family;
    if (category === "explore") {
      const read = family === "file-read" ? buildReadSummary(tool) : null;
      if (read?.entryType === "file" && read.path) {
        reads.add(summaryFilePath(read.path, workspacePath));
      } else {
        counts.explore++;
      }
    } else if (family === "shell") {
      counts.run++;
    } else {
      counts.call++;
    }
  }
  counts.read = reads.size;
  const text = actionLabels(intl, counts).join(intl.formatMessage({ id: "chat.summaryGroup.separator" }));
  return text.slice(0, 1).toUpperCase() + text.slice(1);
}

export function formatAssistantSummaryStatistics(
  items: readonly ConversationAssistantWorkRenderItem[],
  intl: IntlInstance,
  workspacePath?: string,
  completed = false,
): string {
  let explore = 0,
    run = 0,
    unresolved = 0;
  const files = new Set<string>();
  const incomplete = { failed: 0, cancelled: 0, unfinished: 0 };
  for (const item of items) {
    const category =
      item.kind === "agentToolCall" ? null : getAssistantSummaryToolCategory(item.row);
    if (category && item.row.kind === "toolCall") {
      const status = incompleteAction(item.row, completed);
      if (status) {
        incomplete[status]++;
        continue;
      }
    }
    if (category === "explore") explore++;
    // 统计工具调用，不统计返回的目标数；同一会话的多次操作也分别计数。
    if (category === "run" || category === "session") run++;
    if (category === "change" && item.row.kind === "toolCall") {
      const paths = changedPaths(item.row);
      if (!paths.length) unresolved++;
      for (const path of paths) files.add(summaryFilePath(path, workspacePath));
    }
  }
  const parts = (
    [
      ["explore", explore],
      ["run", run],
      ["change", files.size],
      ["unresolved", unresolved],
    ] as const
  )
    .filter(([, count]) => count > 0)
    .map(([category, count]) =>
      // 项目 intl 只替换占位符，不解析 ICU；复用 one/other 键，避免把模板原文显示给用户。
      intl.formatMessage(
        {
          id: `chat.summaryGroup.${category}.${completed ? "completed." : ""}${count === 1 ? "one" : "other"}`,
        },
        { count },
      ),
    );
  return (
    [...actionLabels(intl, incomplete), ...parts].join(intl.formatMessage({ id: "chat.summaryGroup.separator" })) ||
    intl.formatMessage({ id: "chat.summaryGroup.reasoning" })
  );
}

/** 整轮可见尾项决定可追加的组；不能把 history/正文的展示拆分当成独立生命周期。 */
export function getAssistantSummaryTailRowId(
  rows: readonly ConversationRow[],
  visibility: ConversationReasoningVisibility & { messageStreamShowTodos?: boolean },
): number | undefined {
  if (rows.at(-1)?.kind === "userInput") return undefined;
  const workRows = rows.filter(
    (row): row is AssistantWorkRow => row.kind !== "turnHeader" && row.kind !== "userInput",
  );
  return buildAssistantWorkRenderItems(workRows, visibility).at(-1)?.row.rowId;
}

/** 活动摘要与结构闭合分别派生，不能把暂时没有活动项误判为闭合。 */
export function getActiveAssistantSummaryItem(
  items: readonly ConversationAssistantWorkRenderItem[],
) {
  for (let index = items.length - 1; index >= 0; index--) {
    const item = items[index]!;
    const row = item.row;
    if (
      row.kind === "reasoning"
        ? row.state === "streaming"
        : row.kind === "toolCall" && (row.status === "inputStreaming" || row.status === "running")
    )
      return item;
  }
  return undefined;
}

/** 只为统计选择代表图标，不改变工具顺序或活动摘要的图标。 */
export function getAssistantSummaryIconItem(items: readonly ConversationAssistantWorkRenderItem[]) {
  let selected: ConversationAssistantWorkRenderItem | undefined;
  let selectedPriority = Infinity;
  for (const item of items) {
    const category = getAssistantSummaryToolCategory(item.row);
    if (!category || item.row.kind !== "toolCall") continue;
    const tool = toolCallRowToLegacyNode(item.row).toolCall;
    const priority = [tool.toolName, tool.kind].some(isGloomCuaToolName)
      ? 0
      : resolveToolCallIdentity(tool).family === "node-repl"
        ? 1
        : category === "change"
          ? 2
          : category === "run"
            ? 3
            : 4;
    if (priority < selectedPriority) {
      selected = item;
      selectedPriority = priority;
    }
  }
  return selected;
}

/** 仅 Change 的计数可展示文件；思考不计数，混合工具保留原统计。 */
export function getAssistantSummaryChangeFiles(
  items: readonly ConversationAssistantWorkRenderItem[],
  workspacePath?: string,
) {
  const files = new Map<string, ReturnType<typeof readRawToolCallFileSummaries>[number]>();
  let unresolved = 0;
  for (const item of items) {
    const category = getAssistantSummaryToolCategory(item.row);
    if (category && category !== "change") return undefined;
    if (category !== "change" || item.row.kind !== "toolCall") continue;
    if (incompleteAction(item.row, true)) return undefined;
    const summaries = fileSummaries(item.row);
    if (!summaries.length) unresolved++;
    for (const file of summaries) {
      const path = summaryFilePath(file.path, workspacePath);
      if (!files.has(path)) files.set(path, { ...file, path });
    }
  }
  return files.size ? { files: [...files.values()], unresolved } : undefined;
}
