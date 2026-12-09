import { ServiceChannels } from "@gloom/shared";
import type {
  TraceId,
  GloomAgentMcpServer,
  GloomDeliveryKind,
  GloomMessageWithParts,
  ModelSelection,
  GloomPermissionRequestParams,
  GloomProviderRuntimeHeadersRequestParams,
  GloomUserInputRequestParams,
  GloomUserInputResponse,
  GloomSessionInfo,
  GloomSessionImportHistory,
  GloomSessionEvent,
  GloomSessionMode,
  GloomSessionPersistence,
  GloomSessionStateSnapshot,
  GloomStateUpdatedNotification,
  GloomWorkspacePresentation,
} from "@gloom/shared";
import { createServiceDescriptor } from "#src/descriptors.js";
import type { ProviderRuntimeHeadersUiResponse } from "#src/gloom-agent/gloomAgent.js";

export interface GloomSessionWorkspaceTarget {
  workspacePath: string;
  workspaceIdentity?: string;
  remoteSessionId?: string;
}

export type GloomSessionReadWorkspacePresentationParams = GloomSessionWorkspaceTarget;

export interface GloomTaskTarget extends GloomSessionWorkspaceTarget {
  sessionId: string;
}

export interface GloomSessionCreateParams extends GloomSessionWorkspaceTarget {
  /** 仅导入事务使用的预分配 ID；普通新会话继续由 Agent 分配。 */
  sessionId?: string;
  sessionTraceId?: TraceId;
  parentSessionId?: string;
  mode?: GloomSessionMode;
  model?: ModelSelection;
  persistence?: GloomSessionPersistence;
  thoughtLevel?: string;
  mcpServers?: GloomAgentMcpServer[];
  importedHistory?: GloomSessionImportHistory;
}

export interface GloomSessionResumeParams extends GloomTaskTarget {
  model?: ModelSelection;
  thoughtLevel?: string;
  mcpServers?: GloomAgentMcpServer[];
  /**
   * 默认广播 resume 得到的历史快照，并让 shadow 订阅请求初始 snapshot。
   * 续聊发送前的 runtime 预恢复会关闭它，避免旧终态快照覆盖本地已开始的新输入运行态。
   */
  broadcastSnapshot?: boolean;
}

export interface GloomSessionListParams extends GloomSessionWorkspaceTarget {
  limit?: number;
}

export interface GloomSessionReadParams extends GloomTaskTarget {
  deliveryKind?: GloomDeliveryKind;
  messageLimit?: number;
  afterSeq?: number;
}

export interface GloomSessionMessagesParams extends GloomTaskTarget {
  afterMessageId?: string;
  limit?: number;
}

export interface GloomSessionEventsParams extends GloomTaskTarget {
  afterSeq?: number;
  limit?: number;
}

export interface GloomSessionSetModelParams extends GloomTaskTarget {
  model: ModelSelection;
  expectedRevision?: number;
  persistAsWorkspaceLastUsed?: boolean;
}

export interface GloomSessionSetThoughtLevelParams extends GloomTaskTarget {
  thoughtLevel?: string;
  expectedRevision?: number;
  persistAsWorkspaceLastUsed?: boolean;
}

export interface GloomSessionSetModeParams extends GloomTaskTarget {
  mode: GloomSessionMode;
  expectedRevision?: number;
}

export interface GloomSessionRespondProviderRuntimeHeadersParams extends GloomTaskTarget {
  requestId: string;
  response: ProviderRuntimeHeadersUiResponse;
}

export interface GloomSessionSubscribeParams extends GloomTaskTarget {
  deliveryKind: GloomDeliveryKind;
  afterSeq?: number;
  includeSnapshot?: boolean;
  eventCoalescing?: {
    mode: "background-summary";
    intervalMs?: number;
  };
}

export type GloomSessionServiceEvent =
  | { type: "session.event"; event: GloomSessionEvent }
  | { type: "state.updated"; notification: GloomStateUpdatedNotification }
  | { type: "permission.request"; request: GloomPermissionRequestParams }
  | { type: "userInput.request"; request: GloomUserInputRequestParams }
  | {
      type: "userInput.response";
      requestId: string;
      response: GloomUserInputResponse;
    }
  | { type: "providerRuntimeHeaders.request"; request: GloomProviderRuntimeHeadersRequestParams }
  | { type: "snapshot"; snapshot: GloomSessionStateSnapshot };

export interface GloomSessionInitializeResult {
  available: boolean;
  workspaceKey: string;
  protocolName?: string;
  protocolVersion?: number;
  transportKind?: "stdio" | "websocket";
  reason?: string;
  reasonCode?: "provider_not_ready";
}

export interface GloomSessionWorkspaceRuntimeIdentity {
  generation: number;
  identity: string;
  processId?: number;
  workspaceKey: string;
}

export interface IGloomSessionService {
  initializeWorkspace(params: GloomSessionWorkspaceTarget): Promise<GloomSessionInitializeResult>;
  getWorkspaceRuntimeIdentity(
    params: GloomSessionWorkspaceTarget,
  ): Promise<GloomSessionWorkspaceRuntimeIdentity>;
  readWorkspacePresentation(
    params: GloomSessionReadWorkspacePresentationParams,
  ): Promise<GloomWorkspacePresentation>;
  createSession(params: GloomSessionCreateParams): Promise<GloomSessionStateSnapshot>;
  resumeSession(params: GloomSessionResumeParams): Promise<GloomSessionStateSnapshot>;
  listSessions(params: GloomSessionListParams): Promise<GloomSessionInfo[]>;
  readSession(params: GloomSessionReadParams): Promise<GloomSessionStateSnapshot>;
  readSessionMessages(params: GloomSessionMessagesParams): Promise<GloomMessageWithParts[]>;
  readSessionEvents(params: GloomSessionEventsParams): Promise<GloomSessionEvent[]>;
  promoteDeferredDraftSession(params: GloomTaskTarget): Promise<void>;
  closeSession(params: GloomTaskTarget): Promise<void>;
  closeDeferredDraftSession(params: GloomTaskTarget): Promise<boolean>;
  setModel(params: GloomSessionSetModelParams): Promise<GloomSessionStateSnapshot>;
  setThoughtLevel(params: GloomSessionSetThoughtLevelParams): Promise<GloomSessionStateSnapshot>;
  setMode(params: GloomSessionSetModeParams): Promise<GloomSessionStateSnapshot>;
  respondProviderRuntimeHeaders(
    params: GloomSessionRespondProviderRuntimeHeadersParams,
  ): Promise<void>;
  // M5 删波次 2：onDynamicSessionEvent（旧 session/subscribe 词表的 renderer 订阅面）
  // 已删除——v4 UI 走 agentService 的 conversation/sessions-index 帧通道，
  // 该方法在 renderer 侧已无任何调用者（grep packages/ui packages/desktop 为零）。
}

export const IGloomSessionService = createServiceDescriptor<IGloomSessionService>(
  ServiceChannels.GloomSession,
);
