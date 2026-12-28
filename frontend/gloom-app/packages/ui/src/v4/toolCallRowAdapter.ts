// v4 ToolCallRow → 旧 ToolCallBlocks 输入形态（TaskChatToolCallTreeNode）适配。
// 纯函数：ToolCallBlock 及其 renderers（execute/read/edit/...）吃的是旧 Gloom Agent 的
// TaskChatToolCall 形态；v4 row 自包含，字段一一映射即可，不需要看别的行。
import { buildGloomStreamingToolInputPreview } from "@gloom/shared";
import type { ToolCallRow } from "@gloom/shared/gloom-protocol-v4";
import type { TaskChatToolCallTreeNode } from "@/lib/toolCallTree.js";
import { normalizeWrappedErrorText } from "@/lib/toolError.js";

// v4 status → 旧 ChatToolCall.status（mapToolStatus 的输入词表：
// pending/in_progress/completed/failed/stopped）。
// pendingApproval 视为 pending：审批中输入已定，展示为待执行。
const STATUS_MAP: Record<ToolCallRow["status"], string> = {
  inputStreaming: "pending",
  pendingApproval: "pending",
  running: "in_progress",
  success: "completed",
  error: "failed",
  cancelled: "stopped",
};

interface ResolvedToolInputPreview {
  input: unknown;
  inputPreviewComplete?: boolean;
  streamingRawInputLength?: number;
}

function isEmptyPlainRecord(value: unknown): boolean {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    Object.keys(value).length === 0
  );
}

/** input 缺席时，用 v4 inputText 还原完整或流式半截工具参数预览。 */
function resolveToolInputPreview(row: ToolCallRow): ResolvedToolInputPreview {
  if (row.input !== undefined) {
    return {
      input: row.input,
      inputPreviewComplete: true,
      ...(row.inputText.length > 0 ? { streamingRawInputLength: row.inputText.length } : {}),
    };
  }
  if (!row.inputText) {
    return { input: undefined };
  }
  const preview = buildGloomStreamingToolInputPreview(row.inputText);
  return {
    input: isEmptyPlainRecord(preview.input) ? undefined : preview.input,
    inputPreviewComplete: preview.complete,
    streamingRawInputLength: row.inputText.length,
  };
}

function readNonEmptyString(value: unknown): string | undefined {
  if (typeof value !== "string") {
    return undefined;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : undefined;
}

function resolveV4ToolErrorText(row: ToolCallRow): string | undefined {
  if (row.status !== "error") {
    return undefined;
  }

  const directMessage = readNonEmptyString(row.error?.message);
  if (directMessage) {
    return directMessage;
  }

  const outputText = readNonEmptyString(row.output?.text);
  if (outputText) {
    return normalizeWrappedErrorText(outputText);
  }

  return readNonEmptyString(row.error?.code);
}

const AGENT_TOOL_NAMES = new Set(["Agent", "Task", "subagent"]);

/**
 * Agent 家族的 input 允许是 JSON 字符串：DSH 内核与 runs JSONL 桥都把工具参数
 * 序列化成字符串投影（zcode 等内核给对象）。不解析时 Agent renderer 的
 * isPlainRecord(input) 读不到 description/subagent_type，卡片标题只能落空。
 */
function resolveAgentToolInput(row: ToolCallRow, previewed: unknown): unknown {
  if (!AGENT_TOOL_NAMES.has(row.toolName) || typeof previewed !== "string") {
    return previewed;
  }
  const trimmed = previewed.trim();
  if (!trimmed.startsWith("{")) {
    return previewed;
  }
  try {
    const parsed: unknown = JSON.parse(trimmed);
    return parsed !== null && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : previewed;
  } catch {
    return previewed;
  }
}

// 只在渲染边界统一内核的工具别名和参数。原始行仍供审批、回放和轨迹使用。
const toolFamilies = new Map<string, string>([
  ["exec_command", "Bash"], ["commandexecution", "Bash"], ["run_shell_command", "Bash"],
  ["powershell", "Bash"], ["pwsh", "Bash"], ["mcp__natsum_shell__powershell", "Bash"],
  ["run_command", "Bash"], ["shell", "Bash"], ["terminal", "Bash"], ["execute", "Bash"],
  ["read_file", "Read"], ["readfile", "Read"], ["write_file", "Write"], ["writefile", "Write"],
  ["edit_file", "Edit"], ["editfile", "Edit"], ["str_replace", "Edit"], ["apply_patch", "ApplyPatch"],
  ["filechange", "ApplyPatch"], ["list_directory", "ls"], ["list_dir", "ls"], ["search_files", "Grep"],
  ["search_text", "Grep"], ["glob_files", "Glob"], ["web_fetch", "WebFetch"], ["web_search", "WebSearch"],
  ["websearch", "WebSearch"], ["webfetch", "WebFetch"],
  ["agent", "Agent"], ["task", "Task"], ["spawn_agent", "Agent"], ["spawnagent", "Agent"],
  ["launch_agent", "Agent"], ["delegate_tasks", "Agent"], ["spawn_subagent", "Agent"], ["subagent_fork", "Agent"],
  ["wait_agent", "TaskOutput"], ["waitagent", "TaskOutput"], ["task_output", "TaskOutput"],
  ["stop_agent", "TaskStop"], ["closeagent", "TaskStop"], ["close_agent", "TaskStop"], ["task_stop", "TaskStop"],
  ["sendinput", "SendMessage"], ["send_input", "SendMessage"], ["send_message", "SendMessage"],
  ["get_goal", "GoalRead"], ["read_goal", "GoalRead"], ["update_goal", "GoalUpdate"], ["create_goal", "GoalCreate"],
  ["goal_read", "GoalRead"], ["goal_update", "GoalUpdate"], ["goal_create", "GoalCreate"],
  ["update_plan", "TodoWrite"], ["write_todos", "TodoWrite"],
  ["plan_exit", "ExitPlanMode"], ["exit_plan_mode", "ExitPlanMode"], ["exit_plan", "ExitPlanMode"],
  ["todo_write", "TodoWrite"], ["todo_read", "TodoRead"], ["ask_user_question", "AskUserQuestion"],
]);

export function isAgentToolName(name: string) {
  return AGENT_TOOL_NAMES.has(toolFamilies.get(name.toLowerCase()) ?? name);
}

export function natsumToolInput(name: string, value: unknown) {
  const key = name.toLowerCase();
  const web = /^(?:mcp__.+__|natsum_web_|.+[./:])(web_search|web_fetch)$/.exec(key);
  const research = /^(?:mcp__natsum_host__|natsum_host_|natsum_host[./:])(knowledge_search|knowledge_read|knowledge_collect|web_research|browser_search|onion_research)$/.exec(key);
  let toolName = research ? "WebSearch" : toolFamilies.get(web?.[1] ?? key) ?? name;
  let input = value;
  if (typeof input === "string" && input.trimStart().startsWith("{")) {
    try { input = JSON.parse(input); } catch { /* 流式参数尚未收齐。 */ }
  }
  if (input && typeof input === "object" && !Array.isArray(input)) {
    const args = input as Record<string, unknown>;
    // Codex 的 wait 既可能是普通等待，也可以是协作调用，只把有目标的等待映射到 TaskOutput。
    const target = args.task_id ?? args.taskId ?? args.childSessionId ?? args.agent_id ?? args.agentId ?? args.id ??
      (Array.isArray(args.ids) ? args.ids.join(", ") : undefined);
    if (key === "wait" && target) toolName = "TaskOutput";
    if (toolName === "Bash") {
      const command = args.command ?? args.cmd ?? args.script ?? args.argv;
      if (command !== undefined) input = { ...args, command: Array.isArray(command) ? command.join(" ") : command };
    } else if (toolName === "Edit" || toolName === "Write" || toolName === "Read") {
      input = { ...args, file_path: args.file_path ?? args.filePath ?? args.path ?? args.filename,
        ...(toolName === "Edit" ? { old_string: args.old_string ?? args.oldString ?? args.oldText,
          new_string: args.new_string ?? args.newString ?? args.newText } : {}) };
    } else if (toolName === "Grep" || toolName === "Glob") {
      input = { ...args, pattern: args.pattern ?? args.query ?? args.glob };
    } else if (toolName === "WebSearch") {
      const queries = Array.isArray(args.queries) ? args.queries.filter(q => typeof q === "string").join(" · ") : undefined;
      input = { ...args, query: args.query ?? args.q ?? args.search_query ?? queries,
        ...(research ? {natsumResearch:research[1]} : {}) };
    } else if (toolName === "TaskOutput" || toolName === "TaskStop") {
      if (typeof target === "string") input = { ...args, task_id: target };
    } else if (toolName === "SendMessage") {
      input = { ...args, to: args.to ?? args.recipient ?? args.target ?? target,
        message: args.message ?? args.content ?? args.prompt ?? args.text };
    } else if (AGENT_TOOL_NAMES.has(toolName)) {
      input = { ...args, description: args.description ?? args.task ?? args.summary ?? args.message ?? args.prompt,
        subagent_type: args.subagent_type ?? args.agent_type ?? args.agentType ?? args.role ?? args.name };
    } else if (toolName === "TodoWrite" && !args.todos && Array.isArray(args.plan)) {
      input = { ...args, todos: args.plan.map((item) => item && typeof item === "object"
        ? { ...item, content: item.content ?? item.step } : item) };
    }
  }
  return { toolName, input };
}

function toolPresentation(row: ToolCallRow): ToolCallRow {
  const { toolName, input } = natsumToolInput(row.toolName, row.input);
  // ACP、Pi 和 Claude 有时用 content 数组发送纯文本。含图片、资源或额外结构时保留原文。
  let output = row.output;
  const text = output?.text;
  if (output && text && /^[[{]/.test(text.trimStart())) {
    try {
      const value = JSON.parse(text);
      const blocks = Array.isArray(value) ? value : value?.content;
      if (Array.isArray(blocks) && blocks.length && blocks.every(block =>
        (block?.type === "text" && typeof block.text === "string") ||
        (block?.type === "content" && block.content?.type === "text" && typeof block.content.text === "string")
      )) output = { ...output, text: blocks.map(block => block.text ?? block.content.text).join("\n") };
    } catch { /* 非 JSON 或流式输出保留原文。 */ }
  }
  return { ...row, toolName, input, output };
}

export function toolCallRowToLegacyNode(source: ToolCallRow): TaskChatToolCallTreeNode {
  const row = toolPresentation(source);
  const legacyStatus = STATUS_MAP[row.status];
  const errorText = resolveV4ToolErrorText(row);
  const inputPreview = resolveToolInputPreview(row);
  // CUA 等结构化展示事实位于 output.display；顶层 display 仅是旧 Node REPL 图片通道。
  // 优先读取 canonical output，同时保留旧快照和 Browser 轮尾截图的兼容路径。
  const display = row.output?.display ?? row.display;
  // CUA v1 历史 display 会重复保存 input；工具调用行已经持有唯一输入，桥接时丢弃旧副本。
  const legacyDisplay =
    display?.kind === "cua" ? (({ input: _legacyInput, ...rest }) => rest)(display) : display;
  return {
    toolCall: {
      toolId: row.toolCallId,
      toolName: row.toolName,
      // kind 兼容旧聚合分类：v4 下没有旧 Gloom Agent 快照形态，直接用固定工具名。
      kind: row.toolName,
      input: resolveAgentToolInput(row, inputPreview.input),
      status: legacyStatus,
      output: row.output?.text,
      // V4 ToolCallRow 没有 legacy taskNotification raw；background Agent
      // 的终态摘要只落在 output。Agent renderer 读取 content 展示活动结果，因此在
      // Agent/Task/subagent 行显式桥接，避免失败详情虽已投影却仍只显示一张空卡。
      ...(AGENT_TOOL_NAMES.has(row.toolName) && row.output?.text
        ? { content: row.output.text }
        : {}),
      // v4 row 是自包含投影，部分 provider 只把工具失败正文塞进 output，
      // 不补回 legacy error 会让 ToolOutput 看不到失败原因，只剩一张空的 failed 摘要。
      error: errorText,
      raw: {
        error: row.error,
        rawOutput: source.output?.text,
        outputPreview: row.outputPreview,
        outputTruncated: row.output?.truncated,
        status: legacyStatus,
        toolCallId: row.toolCallId,
        toolName: source.toolName,
        v4Status: row.status,
        ...(row.cuaApp ? { cuaApp: row.cuaApp } : {}),
        ...(legacyDisplay ? { display: legacyDisplay } : {}),
        // R7：运行中进度（MCP notifications/progress）供 McpToolCallBlock 头部进度条消费。
        ...(row.progress ? { progress: row.progress } : {}),
        inputPreviewComplete: inputPreview.inputPreviewComplete,
        streamingRawInputLength: inputPreview.streamingRawInputLength,
      },
      startedAt: typeof row.startedAt === "number" ? row.startedAt : undefined,
    },
    // subagent 不内嵌 child rows；v4 工具行没有子树，嵌套工具在旧形态里也
    // 由独立 row（subagent/toolCall）表达。
    childToolCalls: [],
  };
}
