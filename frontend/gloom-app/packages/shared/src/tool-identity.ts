export const GLOOM_KNOWN_TOOL_NAMES = [
  "Read",
  "Write",
  "Edit",
  "ApplyPatch",
  "Bash",
  "Glob",
  "Grep",
  "WebFetch",
  "WebSearch",
  "web_search",
  "TodoRead",
  "TodoWrite",
  "GoalRead",
  "ReadSessionContext",
  "AskUserQuestion",
  "SendMessage",
  "RespondToCoordinator",
  "TaskOutput",
  "TaskStop",
  "js",
  "js_reset",
  "js_add_node_module_dir",
  "mcp__node_repl__js",
  "mcp__node_repl__js_reset",
  "mcp__node_repl__js_add_node_module_dir",
  "Agent",
  "Task",
  // DSH 原生内核的子代理工具名（小写）。与 Agent/Task 同属 agent family：
  // 未登记时 subagent 工具行 identity 退回 unknown，子代理卡片会掉进
  // raw fallback renderer，只显示"工具调用已执行"。
  "subagent",
  // DSH agent-team 的消息工具（wire 名小写带下划线）。未登记时团队消息
  // 行会掉进 raw fallback；登记进 message family 后复用消息卡片。
  "send_message",
  "Skill",
  "CreateWorkflow",
  // 修订入口：登记进 workflow family 让确认窗
  // 按 family 选中运行确认块；工具行侧则按名先分流（resolveRenderer.ts），family 兜底不会吞掉它。
  "AmendWorkflow",
  // 留白补全（docs/dynamic-workflow/launch.md「The `FillWorkflowHole` tool」）：同 AmendWorkflow 登记进
  // workflow family——确认窗按 family 选运行确认块；工具行侧按名先分流到 CreateWorkflow 渲染器换留白词汇。
  "FillWorkflowHole",
  // 原生内核（Pi / Codex / 宿主工具循环）的小写工具名。Gloom 家族按名字小写匹配；
  // 不登记时这些调用会掉进 unknown 兜底卡，命令全文变成"工具名"。
  "ls",
  "find",
  "read_file",
  "list_files",
  "search_files",
  "inspect_shell",
  "write_file",
  "edit_file",
  "make_directory",
  "view_image",
  // wire 名就是 snake_case 的 submit_result（仓库里唯一一个），下划线必须字面在场：
  // 未登记时 UI identity 退回 unknown，动态工作流 actor 的提交会落到 raw fallback renderer。
  "submit_result",
] as const;

export type GloomKnownToolName = (typeof GLOOM_KNOWN_TOOL_NAMES)[number];

export type GloomToolFamily =
  | "file-read"
  | "file-write"
  | "shell"
  | "search"
  | "web-fetch"
  | "todo"
  | "ask-user-question"
  | "agent"
  | "skill"
  | "goal"
  | "session-context"
  | "message"
  | "task-control"
  | "node-repl"
  | "workflow";

const TOOL_FAMILY_BY_NAME: Record<GloomKnownToolName, GloomToolFamily> = {
  Read: "file-read",
  Write: "file-write",
  Edit: "file-write",
  ApplyPatch: "file-write",
  Bash: "shell",
  Glob: "search",
  Grep: "search",
  WebFetch: "web-fetch",
  WebSearch: "search",
  web_search: "search",
  TodoRead: "todo",
  TodoWrite: "todo",
  GoalRead: "goal",
  ReadSessionContext: "session-context",
  AskUserQuestion: "ask-user-question",
  SendMessage: "message",
  RespondToCoordinator: "message",
  TaskOutput: "task-control",
  // TaskStop 未登记时 UI identity 会退回 unknown，最终落到 raw fallback renderer。
  TaskStop: "task-control",
  js: "node-repl",
  js_reset: "node-repl",
  js_add_node_module_dir: "node-repl",
  // node_repl 由 MCP 暴露，进入 UI 的工具名因此带 MCP 前缀。
  // 若这里只登记旧 built-in 名称，专用 REPL renderer 会退回 unknown fallback。
  mcp__node_repl__js: "node-repl",
  mcp__node_repl__js_reset: "node-repl",
  mcp__node_repl__js_add_node_module_dir: "node-repl",
  Agent: "agent",
  Task: "agent",
  // DSH 原生内核的子代理工具名，与 Agent/Task 同族；见 GLOOM_KNOWN_TOOL_NAMES 注释。
  subagent: "agent",
  // DSH agent-team 消息工具，与 SendMessage/RespondToCoordinator 同族。
  send_message: "message",
  Skill: "skill",
  CreateWorkflow: "workflow",
  AmendWorkflow: "workflow",
  FillWorkflowHole: "workflow",
  submit_result: "workflow",
  // 原生内核工具名与家族对应，见上方 GLOOM_KNOWN_TOOL_NAMES 注释。
  ls: "search",
  find: "search",
  list_files: "search",
  search_files: "search",
  read_file: "file-read",
  view_image: "file-read",
  inspect_shell: "shell",
  write_file: "file-write",
  edit_file: "file-write",
  make_directory: "file-write",
};

const TOOL_NAME_BY_LOWER = new Map<string, GloomKnownToolName>(
  GLOOM_KNOWN_TOOL_NAMES.map((toolName) => [toolName.toLowerCase(), toolName]),
);

export function normalizeGloomToolName(
  value: string | null | undefined,
): GloomKnownToolName | null {
  const normalized = value?.trim();
  if (!normalized) {
    return null;
  }

  return TOOL_NAME_BY_LOWER.get(normalized.toLowerCase()) ?? null;
}

export function getGloomToolFamilyForName(
  value: string | null | undefined,
): GloomToolFamily | null {
  const toolName = normalizeGloomToolName(value);
  return toolName ? TOOL_FAMILY_BY_NAME[toolName] : null;
}

export function isGloomToolFamily(
  value: string | null | undefined,
  family: GloomToolFamily,
): boolean {
  return getGloomToolFamilyForName(value) === family;
}

export function isGloomFileContentWriteToolName(value: string | null | undefined): boolean {
  return normalizeGloomToolName(value) === "Write";
}
