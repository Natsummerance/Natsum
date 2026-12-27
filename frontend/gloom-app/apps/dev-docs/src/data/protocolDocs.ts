export type ConceptKind = "id" | "state" | "protocol" | "runtime" | "compat";

export interface Concept {
  id: string;
  name: string;
  kind: ConceptKind;
  summary: string;
  lifecycle: string;
  owner: string;
  source: string;
  aliases?: string[];
  related: string[];
}

export interface FlowStep {
  id: string;
  title: string;
  actor: string;
  detail: string;
  conceptIds: string[];
}

export type StdioTrafficDirection = "app-to-agent" | "agent-to-app" | "agent-stderr";

export type StdioTrafficKind = "request" | "response" | "notification" | "stderr";

export interface StdioTrafficFrame {
  id: string;
  timestamp: string;
  direction: StdioTrafficDirection;
  kind: StdioTrafficKind;
  method?: string;
  messageId?: string;
  sessionId?: string;
  inputId?: string;
  summary: string;
  bytes: number;
  latencyMs?: number;
  linkedId?: string;
  raw: string;
}

export interface StdioTrafficLogField {
  name: string;
  type: string;
  meaning: string;
}

export interface StdioTrafficReadStep {
  id: string;
  title: string;
  command: string;
  detail: string;
}

export const concepts: Concept[] = [
  {
    id: "sessionId",
    name: "sessionId",
    kind: "id",
    summary: "Agent server 生成的会话主键，Gloom Protocol 里的核心实体 ID。",
    lifecycle:
      "由 `session/create` 创建；`session/resume` 复用；会随 snapshot、event、message、part 全程回传。",
    owner: "agent server",
    source: "apps/gloom-cli/packages/contracts/src/interfaces/shared.ts#createSessionId",
    aliases: ["legacy acpSessionId"],
    related: ["taskId", "traceId", "turnId", "messageId"],
  },
  {
    id: "taskId",
    name: "taskId",
    kind: "id",
    summary: "App/UI 任务列表里的产品层 ID。Gloom Agent 路径迁移后应等同或映射到 sessionId。",
    lifecycle:
      "UI task 列表、缓存、导航和本地持久化使用；进入 Gloom Protocol 时必须找到对应 sessionId。",
    owner: "app/ui",
    source: "packages/shared/src/gloom-task-types.ts#GloomTaskMeta",
    related: ["sessionId", "workspaceKey", "activeInputId"],
  },
  {
    id: "traceId",
    name: "traceId",
    kind: "id",
    summary: "观测链路 ID，用于日志、事件 envelope、调试面板和跨模块追踪，不再表示一次用户输入。",
    lifecycle:
      "当前 agent server 在创建 session record 时用 UUID 生成 root trace；之后事件 envelope 带同一观测 trace。",
    owner: "agent runtime / protocol server",
    source:
      "apps/gloom-cli/packages/bootstrap/src/gloom-protocol/server-types.ts#createProtocolTraceId",
    aliases: ["protocol trace", "envelope.traceId"],
    related: ["inputId", "sessionId", "eventEnvelope"],
  },
  {
    id: "inputId",
    name: "inputId",
    kind: "id",
    summary: "每次用户提交输入的归属 ID，用于发送、排队、stop、终态事件收口和 UI stale 判断。",
    lifecycle:
      "UI 在每次直接发送、首发、队列 drain 时创建；通过 `session/send.inputId` 传给 agent；agent 在 turn 事件 payload 里原样回带。",
    owner: "app/ui creates, agent echoes",
    source: "packages/shared/src/gloom-task-types.ts#createInputId",
    aliases: ["clientMessageId 的新名", "per-input id"],
    related: ["activeInputId", "pendingInputId", "traceId"],
  },
  {
    id: "activeInputId",
    name: "activeInputId",
    kind: "runtime",
    summary: "UI store 里当前正在运行的 inputId，用来保护 stop、立即发送和迟到终态事件。",
    lifecycle:
      "直接发送或队列 drain 开始时写入；收到匹配 inputId 的 completed/failed 后清理或被下一轮覆盖。",
    owner: "renderer store",
    source: "packages/ui/src/store/gloomSessionStoreTypes.ts#TaskRuntimeState",
    aliases: ["activeRunId 的新名"],
    related: ["inputId", "taskRuntimeState", "taskStreamMirrorBatch"],
  },
  {
    id: "clientMessageId",
    name: "clientMessageId",
    kind: "compat",
    summary: "旧字段名，过去承载 UI 每次 prompt 的相关性 ID；已统一改名为 inputId。",
    lifecycle: "旧协议字段；新 Gloom Protocol schema 不再接受它，继续发送会触发 Invalid params。",
    owner: "deprecated",
    source: "dae26032: packages/shared/src/gloom-protocol/index.ts",
    related: ["inputId", "sessionSend"],
  },
  {
    id: "activeRunId",
    name: "activeRunId",
    kind: "compat",
    summary: "旧 UI store 字段名，语义不是观测 trace，而是当前输入归属；已改为 activeInputId。",
    lifecycle:
      "旧 renderer runtime 字段；新代码只在少数 replayable/mirror legacy 字段里保留 runId 名称。",
    owner: "deprecated",
    source: "dae26032: packages/ui/src/store/gloomSessionStoreTypes.ts",
    related: ["activeInputId", "taskRuntimeState"],
  },
  {
    id: "pendingInputId",
    name: "pendingInputId",
    kind: "id",
    summary: "Agent-side turn steering 队列里的等待项 ID，不等同于 UI inputId。",
    lifecycle:
      "运行中追加输入被 agent 接收为 steer queue 时生成；drained/discarded/rejected 事件回带。",
    owner: "agent runtime",
    source:
      "apps/gloom-cli/packages/contracts/src/interfaces/session.port.ts#PendingSteerInputInfo",
    related: ["inputId", "turnId", "turnSteerQueued"],
  },
  {
    id: "turnId",
    name: "turnId",
    kind: "id",
    summary: "Agent core 中一次 turn 的主键；一个 inputId 通常启动或归属到一个 turnId。",
    lifecycle: "agent runtime 在 turn 启动时创建；所有 turn 内事件可携带。",
    owner: "agent runtime",
    source: "apps/gloom-cli/packages/contracts/src/interfaces/shared.ts#createTurnId",
    related: ["sessionId", "inputId", "messageId"],
  },
  {
    id: "messageId",
    name: "messageId",
    kind: "id",
    summary: "消息主键，标识 user/assistant message。",
    lifecycle: "消息创建时生成；message upsert/remove、part、snapshot 都围绕它组织。",
    owner: "agent runtime",
    source: "packages/shared/src/gloom-protocol/index.ts#GloomMessageInfo",
    related: ["partId", "sessionId", "turnId"],
  },
  {
    id: "partId",
    name: "partId",
    kind: "id",
    summary: "消息内部 part 的主键，用于 text、reasoning、tool、patch、compaction 等细粒度更新。",
    lifecycle: "part.started/upserted/delta/remove 时使用。",
    owner: "agent runtime",
    source: "packages/shared/src/gloom-protocol/index.ts#GloomMessagePart",
    related: ["messageId", "toolCallId"],
  },
  {
    id: "toolCallId",
    name: "toolCallId",
    kind: "id",
    summary: "工具调用主键，用于工具状态、权限请求和 active tool projection。",
    lifecycle: "工具 scheduled/started/progress/result/error 流程中保持稳定。",
    owner: "agent runtime",
    source: "packages/shared/src/gloom-protocol/index.ts#GloomActiveToolCall",
    related: ["partId", "permissionRequest"],
  },
  {
    id: "permissionRequest",
    name: "permission request",
    kind: "protocol",
    summary: "Agent 请求用户批准工具调用或风险操作的阻塞交互。",
    lifecycle:
      "server 发起 `interaction/requestPermission`；host 路由给 owner client；结果通过 permission.resolved 回到 session。",
    owner: "agent server + host owner routing",
    source: "packages/shared/src/gloom-protocol/index.ts#gloomPermissionRequestParamsSchema",
    related: ["toolCallId", "deliveryKind", "sessionId"],
  },
  {
    id: "turnSteerQueued",
    name: "turn.steerQueued",
    kind: "protocol",
    summary: "运行中追加输入被 agent-side queue 接收后的事件。",
    lifecycle:
      "UI 在 busy 时提交输入；agent 返回 pendingInputId，并在 drained/discarded/rejected 中更新状态。",
    owner: "agent runtime",
    source: "packages/shared/src/gloom-protocol/index.ts#gloomTurnSteerQueuedEventPayloadSchema",
    related: ["pendingInputId", "turnId", "inputId"],
  },
  {
    id: "eventSeq",
    name: "eventSeq / seq",
    kind: "protocol",
    summary: "Session 事件日志的单调递增序号，是 replayable 恢复和 gap 检测的水位。",
    lifecycle:
      "每个 session 独立递增；desktop continuous 可实时消费，web remote replayable 必须用 afterSeq 补齐。",
    owner: "agent server",
    source: "packages/shared/src/gloom-protocol/index.ts#gloomEventEnvelopeSchema",
    aliases: ["seq"],
    related: ["deliveryKind", "eventEnvelope"],
  },
  {
    id: "deliveryKind",
    name: "deliveryKind",
    kind: "protocol",
    summary: "区分桌面实时链路和手机远控可恢复链路。",
    lifecycle:
      "`session/read`、`session/subscribe` 和事件 envelope 可携带；影响 snapshot/replay 行为。",
    owner: "host / protocol client",
    source: "packages/shared/src/gloom-protocol/index.ts#gloomDeliveryKindSchema",
    related: ["eventSeq", "taskStreamMirrorBatch"],
  },
  {
    id: "workspaceKey",
    name: "workspaceKey",
    kind: "state",
    summary: "workspace 身份隔离 key，优先使用 workspaceIdentity，缺省回退 workspacePath。",
    lifecycle: "用于 tab、缓存、队列、持久化、远程历史匹配等身份/隔离语义。",
    owner: "app/host",
    source: "AGENTS.md Workspace Identity 约束",
    related: ["workspacePath", "workspaceIdentity", "taskId"],
  },
  {
    id: "workspacePath",
    name: "workspacePath",
    kind: "state",
    summary: "真实文件路径，只用于文件读写、命令 cwd、Git 操作和路径展示。",
    lifecycle: "本地 workspace 通常直接使用；远程 workspace 不能只靠它做身份判等。",
    owner: "app/host",
    source: "packages/shared/src/gloom-protocol/index.ts#GloomWorkspaceRef",
    related: ["workspaceIdentity", "workspaceKey"],
  },
  {
    id: "workspaceIdentity",
    name: "workspaceIdentity",
    kind: "state",
    summary: "远程 workspace 的稳定身份，表达 authority + canonicalPath。",
    lifecycle: "远程 SSH/WSL/Docker 必须传递；本地允许为空并回退 workspacePath。",
    owner: "app/host",
    source: "AGENTS.md Workspace Identity 约束",
    related: ["workspacePath", "workspaceKey"],
  },
  {
    id: "eventEnvelope",
    name: "Gloom Event Envelope",
    kind: "protocol",
    summary:
      "Gloom Protocol 事件外壳，承载 eventId、sessionId、turnId、seq、traceId、timestamp、deliveryKind。",
    lifecycle: "所有 `session/event` 通知和 `session/events` 读取结果都使用它。",
    owner: "agent server",
    source: "packages/shared/src/gloom-protocol/index.ts#gloomEventEnvelopeSchema",
    related: ["sessionId", "traceId", "eventSeq", "deliveryKind"],
  },
  {
    id: "sessionSend",
    name: "session/send",
    kind: "protocol",
    summary: "提交用户输入的 Gloom Protocol 方法，立即 ACK，不等待整轮模型生成完成。",
    lifecycle: "client 调用后，agent 后台执行 turn，并通过 session.event/state.updated 推送进度。",
    owner: "protocol client -> agent server",
    source: "packages/shared/src/gloom-protocol/index.ts#gloomSessionSendParamsSchema",
    related: ["sessionId", "inputId", "traceId"],
  },
  {
    id: "taskRuntimeState",
    name: "TaskRuntimeState",
    kind: "runtime",
    summary: "Renderer store 的 task 运行态，只保存 UI 运行需要的 transient 信息。",
    lifecycle: "随 stream、snapshot、queue 和 stop 操作更新；不能作为 server authoritative state。",
    owner: "renderer store",
    source: "packages/ui/src/store/gloomSessionStoreTypes.ts#TaskRuntimeState",
    related: ["activeInputId", "deliveryKind"],
  },
  {
    id: "taskStreamMirrorBatch",
    name: "TaskStreamMirrorBatch",
    kind: "runtime",
    summary:
      "手机远控 replayable 链路的 stream mirror 批次。字段名 runId 保留兼容，但语义上对应当前 input/mirror run。",
    lifecycle: "host 记录运行中流式 op；web remote 用 batchSeq/fromSeq/toSeq 恢复缺口。",
    owner: "host runtime",
    source: "packages/shared/src/gloom-task-types.ts#TaskStreamMirrorBatch",
    related: ["inputId", "activeInputId", "deliveryKind", "eventSeq"],
  },
];

export { structures, type FieldDoc, type StructureDoc } from "./protocolStructures.js";

export const protocolSurfaces = [
  {
    id: "transport",
    title: "Transport Envelope",
    summary:
      "轻量 JSON-RPC 风格：request 有 id/method/params/trace，notification 有 method/params/trace，response 有 id/result 或 id/error。",
    fields: [
      "id",
      "method",
      "params",
      "trace.traceId",
      "trace.parentId",
      "trace.spanId",
      "trace.traceparent",
    ],
    conceptIds: ["traceId", "eventEnvelope"],
  },
  {
    id: "session-methods",
    title: "Session APIs",
    summary:
      "session/create/resume/read/subscribe/send/stop/fork/compact/rewind/close。协议实体叫 session，不叫 task。",
    fields: ["session/create", "session/read", "session/subscribe", "session/send", "session/stop"],
    conceptIds: ["sessionId", "sessionSend", "eventSeq"],
  },
  {
    id: "state-methods",
    title: "State Mutation APIs",
    summary:
      "会话模型选择、思考深度和模式由 agent server 维护；Provider 配置由 Environment Config 与进程 Registry 管理。",
    fields: [
      "session/setModel",
      "session/setThoughtLevel",
      "session/setMode",
      "workspace/readPresentation",
    ],
    conceptIds: ["sessionId", "workspaceKey"],
  },
  {
    id: "blocking",
    title: "Blocking Interactions",
    summary:
      "权限和用户输入走 server-to-client request，host 负责 owner 路由与 pending request 恢复。",
    fields: ["interaction/requestPermission", "interaction/requestUserInput", "pendingRequestIds"],
    conceptIds: ["permissionRequest", "deliveryKind", "sessionId"],
  },
];

export const flows: FlowStep[] = [
  {
    id: "create-session",
    title: "创建会话",
    actor: "UI -> host -> agent server",
    detail:
      "UI 调用 session/create，传 workspace/mode/model。server 生成 sessionId 和 root traceContext，返回 SessionStateSnapshot。",
    conceptIds: ["sessionId", "traceId", "workspaceKey"],
  },
  {
    id: "send-input",
    title: "提交输入",
    actor: "UI",
    detail:
      "UI 为本次输入生成 inputId，写入 activeInputId，然后调用 session/send({ sessionId, inputId, content })。",
    conceptIds: ["inputId", "activeInputId", "sessionSend"],
  },
  {
    id: "ack-background",
    title: "立即 ACK",
    actor: "agent server",
    detail:
      "session/send 只确认收到输入，不等待模型输出。后台 turn 继续运行，状态变化由 events/state.updated 推送。",
    conceptIds: ["sessionSend", "eventEnvelope"],
  },
  {
    id: "turn-events",
    title: "事件回流",
    actor: "agent runtime -> host -> UI",
    detail:
      "turn.started/completed/failed payload 回带 inputId；event envelope 保留 traceId 和 seq。",
    conceptIds: ["inputId", "traceId", "eventSeq"],
  },
  {
    id: "terminal-guard",
    title: "终态收口",
    actor: "UI projection",
    detail:
      "completed/failed 只有在 event.inputId 匹配 activeInputId 时才能关闭当前 assistant。旧 input 的迟到事件会被忽略。",
    conceptIds: ["activeInputId", "inputId", "taskRuntimeState"],
  },
  {
    id: "remote-replay",
    title: "远控恢复",
    actor: "web remote",
    detail:
      "web-remote-replayable 使用 snapshot + afterSeq + mirror batch 恢复。legacy runId 字段按 inputId 语义处理。",
    conceptIds: ["deliveryKind", "eventSeq", "taskStreamMirrorBatch"],
  },
];

export const stdioTrafficLogFields: StdioTrafficLogField[] = [
  {
    name: "ts",
    type: "ISO timestamp",
    meaning: "proxy 写入磁盘的时间，用于按本机时间排序和定位。",
  },
  {
    name: "workspaceKey",
    type: "string",
    meaning: "身份隔离 key，远程 workspace 使用 workspaceIdentity，本地回退 workspacePath。",
  },
  {
    name: "pid",
    type: "number",
    meaning: "agent 子进程 pid；同一个 workspace 重启后会出现新的 pid 文件。",
  },
  {
    name: "direction",
    type: "app-to-agent | agent-to-app | agent-stderr",
    meaning: "帧方向：写入 stdin、读取 stdout，或 agent stderr 旁路。",
  },
  {
    name: "raw",
    type: "string",
    meaning: "原始行内容。stdout/stdin 必须保持一行 JSON，stderr 可以是普通文本。",
  },
  {
    name: "message",
    type: "object | null",
    meaning: "raw 可解析为 Gloom Protocol 消息时的结构化结果；stderr 或解析失败时为空。",
  },
  {
    name: "parseError",
    type: "string | null",
    meaning: "解析失败原因。proxy 不应因此截断转发，只在查看器里标红。",
  },
];

export const stdioTrafficReadSteps: StdioTrafficReadStep[] = [
  {
    id: "tail-current",
    title: "实时跟随当前文件",
    command: "cat ~/.gloom/v2/dev/stdio-traffic/<workspaceHash>/latest.txt",
    detail: "适合临时排查，按写入顺序看每一行 traffic record。",
  },
  {
    id: "pretty-stdin",
    title: "只看 app 发给 agent",
    command: "jq 'select(.direction == \"app-to-agent\") | .message' < traffic.ndjson",
    detail: "用于确认 session/send、session/stop、permission response 是否真的发出。",
  },
  {
    id: "pair-by-id",
    title: "按 JSON-RPC id 配对",
    command: "jq 'select(.message.id == 7)' < traffic.ndjson",
    detail: "同一个 id 的 request/response 放在一起，能快速看出耗时和结果。",
  },
];

export const stdioTrafficFrames: StdioTrafficFrame[] = [
  {
    id: "frame-001",
    timestamp: "10:42:18.124",
    direction: "app-to-agent",
    kind: "request",
    method: "session/create",
    messageId: "1",
    summary: "创建本地 workspace 会话",
    bytes: 428,
    linkedId: "frame-002",
    raw: `{
  "id": 1,
  "method": "session/create",
  "params": {
    "workspace": {
      "workspacePath": "/Users/dev/workspace/z-code",
      "workspaceKey": "/Users/dev/workspace/z-code"
    },
    "deliveryKind": "desktop-continuous"
  }
}`,
  },
  {
    id: "frame-002",
    timestamp: "10:42:18.191",
    direction: "agent-to-app",
    kind: "response",
    messageId: "1",
    sessionId: "sess_6b6a",
    summary: "返回 SessionStateSnapshot",
    bytes: 1816,
    latencyMs: 67,
    linkedId: "frame-001",
    raw: `{
  "id": 1,
  "result": {
    "session": {
      "sessionId": "sess_6b6a",
      "status": "ready"
    },
    "runtime": {
      "eventSeq": 0,
      "deliveryKind": "desktop-continuous"
    }
  }
}`,
  },
  {
    id: "frame-003",
    timestamp: "10:42:21.004",
    direction: "app-to-agent",
    kind: "request",
    method: "session/send",
    messageId: "2",
    sessionId: "sess_6b6a",
    inputId: "inp_a31c",
    summary: "提交用户输入并立即 ACK",
    bytes: 612,
    linkedId: "frame-004",
    raw: `{
  "id": 2,
  "method": "session/send",
  "params": {
    "sessionId": "sess_6b6a",
    "inputId": "inp_a31c",
    "content": "看一下 stdio traffic"
  }
}`,
  },
  {
    id: "frame-004",
    timestamp: "10:42:21.011",
    direction: "agent-to-app",
    kind: "response",
    messageId: "2",
    sessionId: "sess_6b6a",
    inputId: "inp_a31c",
    summary: "session/send ack，不等待模型完成",
    bytes: 96,
    latencyMs: 7,
    linkedId: "frame-003",
    raw: `{
  "id": 2,
  "result": {
    "accepted": true,
    "inputId": "inp_a31c"
  }
}`,
  },
  {
    id: "frame-005",
    timestamp: "10:42:21.036",
    direction: "agent-to-app",
    kind: "notification",
    method: "session/event",
    sessionId: "sess_6b6a",
    inputId: "inp_a31c",
    summary: "turn.started 事件，payload 回带 inputId",
    bytes: 744,
    raw: `{
  "method": "session/event",
  "params": {
    "sessionId": "sess_6b6a",
    "seq": 1,
    "traceId": "tr_9f20",
    "payload": {
      "type": "turn.started",
      "inputId": "inp_a31c",
      "turnId": "turn_01"
    }
  }
}`,
  },
  {
    id: "frame-006",
    timestamp: "10:42:21.212",
    direction: "agent-stderr",
    kind: "stderr",
    sessionId: "sess_6b6a",
    summary: "agent stderr 只作为旁路观察，不进入协议解析",
    bytes: 118,
    raw: "[gloom-agent] model provider ready provider=gloom model=gloom-4.7",
  },
  {
    id: "frame-007",
    timestamp: "10:42:22.842",
    direction: "agent-to-app",
    kind: "notification",
    method: "session/event",
    sessionId: "sess_6b6a",
    inputId: "inp_a31c",
    summary: "assistant text part delta",
    bytes: 532,
    raw: `{
  "method": "session/event",
  "params": {
    "sessionId": "sess_6b6a",
    "seq": 8,
    "payload": {
      "type": "message.part.delta",
      "inputId": "inp_a31c",
      "delta": "可以，用 traffic inspector 看。"
    }
  }
}`,
  },
  {
    id: "frame-008",
    timestamp: "10:42:24.509",
    direction: "agent-to-app",
    kind: "notification",
    method: "session/event",
    sessionId: "sess_6b6a",
    inputId: "inp_a31c",
    summary: "turn.completed，UI 用 inputId 收口",
    bytes: 604,
    raw: `{
  "method": "session/event",
  "params": {
    "sessionId": "sess_6b6a",
    "seq": 12,
    "payload": {
      "type": "turn.completed",
      "inputId": "inp_a31c",
      "resultType": "success"
    }
  }
}`,
  },
];
