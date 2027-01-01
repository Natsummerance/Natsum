import { createContext, useContext, useSyncExternalStore } from "react";
import type { GloomSlashCommand } from "@gloom/shared";
import type { CommandEnvelope, ConversationSnapshot } from "@gloom/shared/gloom-protocol-v4";
import { commandAckSchema, type CommandAck, type CommandType, type V4ConversationFileRewindPreviewResult, type V4ConversationFileChangesResult, type ConversationRowTarget, type AttachmentRef, type ConversationRow, type QueueState, type SessionPhase, type WorkflowRunState, type PlanState, type SubagentProjectionState } from "@gloom/shared/gloom-protocol-v4";
import type { ConversationComposerSendOptions, ConversationComposerSendResult } from "./ConversationComposer.js";
import { createCommandEnvelope } from "./commandFactory.js";
export {selectionSideClientNamespace} from "./composer/composerDraftStore.js";

export interface LocalSnapshot {
  sessionId: string;
  selectionSideSessions?: Array<{id:string;updatedAt:number;hasMessages:boolean}>;
  executor?: string;
  workspaceHookAdmission?: ConversationSnapshot["workspaceHookAdmission"];
  workspaceHooksPresent?: boolean;
  pendingInteractions?: ConversationSnapshot["pendingInteractions"];
  sharedContextImport?: ConversationSnapshot["sharedContextImport"];
  historyRevision?: number;
  rows: ConversationRow[];
  phase: SessionPhase;
  ready: boolean;
  /** turn 运行期间仍允许提交：新消息进入服务端队列而不是被拒绝。 */
  queueable?: boolean;
  goalSupported?: boolean;
  slashCommands?: GloomSlashCommand[];
  activity?: {
    sessionId: string;
    dshSessionBound?: boolean;
    goalOwner?: string;
    plan: PlanState | null;
    subagents: SubagentProjectionState;
    nativeGoal?: {objective: string; status: string; iteration: number; targetId: string} | null;
  };
  /** 当前会话的消息队列投影（原生 QueueState）；空队列时缺省。 */
  queue?: QueueState & {revision?: number; followupMode?: "queue" | "guide"};
  /** 阻塞中的工具确认请求；与原生 pendingInteractions 的 permission 同位。 */
  approval?: LocalApprovalRequest;
  /** 阻塞中的内核提问请求；与原生 pendingInteractions 的 userInput 同位。 */
  question?: LocalQuestionRequest;
  /** 运行已由宿主接收，原生目标引用尚在同步。 */
  acceptedGoal?: string;
  /**
   * 宿主 modes 适配器投影（计划/目标/权限）。本地会话没有 v4 快照，
   * 对话框内的目标胶囊、计划卡与权限状态从这里取数，与原生 SessionPane
   * 读取 snapshot.goal/plan 同位；宿主未提供时缺省。
   */
  mode?: {
    /** The host waits for the permission save before sending a new composer turn. */
    permissionPending?: boolean;
    plan?: { active: boolean; pending: boolean };
    goal?: {
      objective: string; phase: string; revision?: number; id?: string;
      roundsStarted?: number; timeUsedSeconds?: number;
    } | null;
    permissions?: { currentValue?: string };
  };
  /** 工作流运行投影（原生 workflowRuns）；本地会话由宿主从服务侧投影取数。 */
  workflowRuns?: { runs: WorkflowRunState[]; revision: number };
  notice?: string;
}
/** 宿主 Approvals.wait 投出的确认帧；detail 是原生权限弹窗的结构化预览载荷。 */
export interface LocalApprovalRequest {
  requestId: string;
  id: string;
  callId: string;
  name: string;
  summary: string;
  preview: string;
  detail?: unknown;
}
/** 宿主 Questions.wait 投出的提问帧；questions 与原生 userInput payload 同构。 */
export interface LocalQuestionRequest {
  native?: { name?: string; preview?: unknown };
  requestId: string;
  id: string;
  questions: {
    id: string;
    question: string;
    header?: string;
    detail?: string;
    intent?: { kind: string; approve?: string; callId?: string };
    options?: { id: string; label: string; description?: string; kind?: string }[];
    multiple?: boolean;
    allowFreeText?: boolean;
  }[];
}
export interface NatsumTextFiles {
  put(sessionId:string,file:File,signal?:AbortSignal):Promise<AttachmentRef>;
  release(sessionId:string, ref:string):void;
  read(params:{sessionId:string;ref:string;signal?:AbortSignal}):Promise<{bytes:Uint8Array;mediaType:string}>;
}
export interface LocalConversation {
  textFiles?: NatsumTextFiles;
  fileChanges?(sessionId: string, target: ConversationRowTarget): Promise<V4ConversationFileChangesResult>;
  fileRewindPreview?(sessionId: string, target: ConversationRowTarget): Promise<V4ConversationFileRewindPreviewResult>;
  subscribe(listener: () => void): () => void;
  getSnapshot(): LocalSnapshot;
  refreshSlashCommands?(): void;
  refreshAfterFollowUp?(sessionId: string): void;
  send(text: string, options?: ConversationComposerSendOptions): Promise<ConversationComposerSendResult>;
  stop(requestId?: string): Promise<boolean>;
  changeGoal?(action: "create" | "edit" | "pause" | "resume" | "clear", objective?: string): Promise<boolean>;
  select(id?: string): void;
  /** 撤回一条排队消息（原生 deleteQueueItem）。 */
  deleteQueueItem?(queueItemId: string): Promise<void>;
  /** 立即发送一条排队消息（原生 sendQueuedNow：停止当前轮并消费该项）。 */
  sendQueueNow?(queueItemId: string): Promise<void>;
  /** 拖拽排序（原生 reorderQueueItem）；beforeQueueItemId 为空即队尾。 */
  moveQueueItem?(queueItemId: string, beforeQueueItemId: string | null): Promise<void>;
  /** 恢复队列自动派发（原生 setAutoDrain(true)）。 */
  resumeQueue?(): Promise<void>;
  /** 应答工具确认（原生 resolveInteraction 的 permission 分支）。 */
  respondApproval?(requestId: string, id: string, allow: boolean, feedback?: string): Promise<void>;
  /** 应答内核提问（原生 resolveInteraction 的 userInput 分支）；cancelled 即「取消本次提问」。 */
  respondQuestion?(requestId: string, id: string, answers: Record<string, string | string[]>, cancelled?: boolean): Promise<void>;
  /** 通用原生命令桥（宿主实现）：把 V4 命令信封发给本机服务；无实现时渲染层回退 V4 直连。 */
  command?(params: {
    type: string;
    payload: Record<string, unknown>;
    sessionId: string | null;
    commandId: string;
    clientId: string;
    issuedAt: number;
    baseRevision?: number;
    baseLogEpoch?: string;
  }): Promise<Record<string, unknown> | null>;
}

/** 复用原生信封和回执。队列锁按编辑器归属校验，行操作才需要历史版本。 */
export async function dispatchLocalCommand(
  command: NonNullable<LocalConversation["command"]>,
  sessionId: string,
  type: CommandType,
  payload: Record<string, unknown>,
  historyRevision?: number,
): Promise<CommandAck> {
  const envelope = createCommandEnvelope({
    type,
    sessionId,
    payload: payload as never,
    ...(historyRevision === undefined ? {} : { baseRevision: historyRevision, baseLogEpoch: "natsum-host" }),
  });
  return sendLocalEnvelope(command, envelope);
}

/** Gloom 的行内审核已签发完整信封，沿用它的幂等键和客户端身份。 */
export async function sendLocalEnvelope(
  command: NonNullable<LocalConversation["command"]>,
  envelope: CommandEnvelope,
): Promise<CommandAck> {
  const ack = await command({ ...envelope, payload: envelope.payload as Record<string, unknown> });
  return commandAckSchema.parse({
    ...ack,
    commandId: ack?.commandId ?? envelope.commandId,
    revisionAtDecision: ack?.revisionAtDecision ?? ack?.revision ?? envelope.baseRevision ?? 0,
  });
}
export const NatsumConversation = createContext<LocalConversation | null>(null);
const idle = () => () => {};
const empty = () => null;
/** 侧栏只跟随会话身份，避免每个流式分片都刷新 App。 */
export function useNatsumSessionId(includeEmpty = false) {
  const controller = useContext(NatsumConversation);
  return useSyncExternalStore(controller?.subscribe ?? idle, () => {
    const snapshot = controller?.getSnapshot();
    return snapshot && (includeEmpty || snapshot.rows.length) ? snapshot.sessionId : null;
  });
}

export function useNatsumConversation() {
  const controller = useContext(NatsumConversation);
  const state = useSyncExternalStore(controller?.subscribe ?? idle, controller?.getSnapshot ?? empty);
  return controller && state ? { controller, state } : null;
}

/** 只订阅当前父会话的辅助标签元数据，流式分片不重绘整个工作区。 */
export function useNatsumSideSessions(parentId: string | null) {
  const controller = useContext(NatsumConversation);
  return useSyncExternalStore(controller?.subscribe ?? idle, () => {
    const snapshot = controller?.getSnapshot();
    return snapshot?.sessionId === parentId ? snapshot.selectionSideSessions : undefined;
  });
}
