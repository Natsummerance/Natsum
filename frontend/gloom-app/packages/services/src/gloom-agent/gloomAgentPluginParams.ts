import type {
  ModelSelection,
  GloomAgentMcpServer,
  GloomAutomationScheduleRule,
  GloomMcpListMode,
} from "@gloom/shared";
import type { McpAppsAppToolCallResult, McpAppsAppToolDescriptor } from "@gloom/shared/mcp-apps";

export interface GloomAgentWorkspaceTarget {
  workspacePath: string;
  workspaceIdentity?: string;
  /** 远程 workspace 的运行时会话身份；只用于隔离/路由，不能替代 workspacePath。 */
  remoteSessionId?: string;
}

export interface GloomAgentPluginMutationTarget extends GloomAgentWorkspaceTarget {
  /** 仅 Host 观测使用；不会传给 CLI。 */
  telemetry?: {
    entry?:
      | "store_list"
      | "store_detail"
      | "side_pane_market"
      | "recommended_prompt"
      | "recommended_ui"
      | "component_settings";
    client_kind?: "desktop" | "mobile";
    trigger?: "user" | "automatic" | "dependency" | "restore" | "sync";
  };
}

export interface GloomAgentPluginViewParams extends GloomAgentWorkspaceTarget {
  configScope?: "user" | "workspace";
}

export interface GloomAgentListMcpServerStatusesParams extends GloomAgentWorkspaceTarget {
  mcpServers?: GloomAgentMcpServer[];
  mode?: GloomMcpListMode;
}

export interface GloomAgentAddPluginMarketplaceParams extends GloomAgentPluginMutationTarget {
  dryRun?: boolean;
  operationId?: string;
  source: string;
}

export interface GloomAgentRemovePluginMarketplaceParams extends GloomAgentPluginMutationTarget {
  marketplace: string;
}

export interface GloomAgentUpdatePluginMarketplaceParams extends GloomAgentPluginMutationTarget {
  marketplace?: string;
  operationId?: string;
}

export interface GloomAgentInstallPluginParams extends GloomAgentPluginMutationTarget {
  dryRun?: boolean;
  marketplace: string;
  operationId?: string;
  pluginName: string;
  scope?: "user" | "workspace";
}

export interface GloomAgentCancelPluginOperationParams {
  operationId: string;
}

export interface GloomAgentUninstallPluginParams extends GloomAgentPluginMutationTarget {
  marketplace?: string;
  pluginId?: string;
  pluginName?: string;
  removeCache?: boolean;
}

export interface GloomAgentUpdatePluginParams extends GloomAgentPluginMutationTarget {
  pluginId?: string;
  marketplace?: string;
}

export interface GloomAgentRestoreBuiltinPluginParams extends GloomAgentPluginMutationTarget {
  pluginId: string;
}

export interface GloomAgentConfigurePluginParams extends GloomAgentPluginMutationTarget {
  clearOptionKeys?: string[];
  dryRun?: boolean;
  options: Record<string, unknown>;
  pluginId: string;
  scope?: "user" | "workspace";
}

export interface GloomAgentResetPluginConfigParams extends GloomAgentPluginMutationTarget {
  pluginId: string;
  scope?: "user" | "workspace";
}

export interface GloomAgentValidatePluginParams extends GloomAgentWorkspaceTarget {
  marketplace?: string;
  pluginName?: string;
  source?: string;
}

export interface GloomAgentDescribePluginParams extends GloomAgentWorkspaceTarget {
  marketplace: string;
  pluginName: string;
}

export interface GloomAgentSetPluginEnabledParams extends GloomAgentPluginMutationTarget {
  enabled: boolean;
  operationId?: string;
  pluginId: string;
  scope?: "user" | "workspace";
}

/** 信任或撤销项目 `plugins.dirs` 声明的目录插件（docs/plugins/workspace-plugin-dir-trust.md）。 */
export interface GloomAgentSetWorkspacePluginTrustParams extends GloomAgentWorkspaceTarget {
  pluginRoot: string;
  declarationDigest: string;
  trusted: boolean;
}

// Plugin 对话引用 catalog：
// 带 sessionId → session-owned 冻结 catalog（必须路由到持有该 session 的 workspace client）；
// 不带 → workspace 当前 catalog（新建草稿 Picker）。
export interface GloomAgentPluginReferenceCatalogParams extends GloomAgentWorkspaceTarget {
  sessionId?: string;
}

// Composer Skill catalog：与 Plugin 引用相同，以 sessionId 区分 workspace 当前目录和
// resident Session runtime 快照；不参与 Settings 管理目录。
export interface GloomAgentSkillReferenceCatalogParams extends GloomAgentWorkspaceTarget {
  sessionId?: string;
}

/** 插件 UI：UI 发起的 `ui://` 资源读取。 */
export interface GloomAgentReadMcpResourceParams extends GloomAgentWorkspaceTarget {
  instance: import("@gloom/shared/mcp-apps").McpAppInstance;
  sessionId: string;
  pluginId: string;
  serverName: string;
  uri: string;
}

/** 插件 UI 页面发起的 `resources/read`；参数与 readMcpResource 同形，结果受 8 MiB 与 mimeType 白名单约束。 */
export type GloomAgentReadMcpResourceForUiParams = GloomAgentReadMcpResourceParams;

/** 插件 UI：UI 回调本插件工具；不进审批流，归属由 agent 侧 catalog fail closed。 */
export interface GloomAgentCallMcpToolForUiParams extends GloomAgentWorkspaceTarget {
  instance: import("@gloom/shared/mcp-apps").McpAppInstance;
  sessionId: string;
  pluginId: string;
  serverName: string;
  toolName: string;
  arguments?: Record<string, unknown>;
  /** 宿主生成的调用 id，配合 cancelMcpToolCallForUi。 */
  callId: string;
}
/** 插件 UI 页面发起的 resources/list、resources/templates/list、subscribe、unsubscribe。 */
export interface GloomAgentListMcpResourcesForUiParams extends GloomAgentWorkspaceTarget {
  instance: import("@gloom/shared/mcp-apps").McpAppInstance;
  sessionId: string;
  pluginId: string;
  serverName: string;
  cursor?: string;
}
/** App-Provided Tools：实例身份 = 会话 + 沙箱作用域 + 代际。 */
export interface GloomAgentAppToolInstanceForUiParams extends GloomAgentWorkspaceTarget {
  instance: import("@gloom/shared/mcp-apps").McpAppInstance;
  sessionId: string;
  pluginId: string;
  serverName: string;
  scopeId: string;
  generation: number;
}
export interface GloomAgentRegisterAppToolsForUiParams extends GloomAgentAppToolInstanceForUiParams {
  tools: McpAppsAppToolDescriptor[];
}
export interface GloomAgentAppToolCallForUiParams extends GloomAgentAppToolInstanceForUiParams {
  callId: string;
}
export interface GloomAgentResolveAppToolCallForUiParams extends GloomAgentAppToolCallForUiParams {
  result?: McpAppsAppToolCallResult;
  error?: { message: string };
}
export interface GloomAgentMcpResourceSubscriptionForUiParams extends GloomAgentWorkspaceTarget {
  instance: import("@gloom/shared/mcp-apps").McpAppInstance;
  sessionId: string;
  pluginId: string;
  serverName: string;
  scopeId: string;
  generation: number;
  uri: string;
}
export interface GloomAgentCancelMcpToolCallForUiParams extends GloomAgentWorkspaceTarget {
  instance: import("@gloom/shared/mcp-apps").McpAppInstance;
  sessionId: string;
  pluginId: string;
  serverName: string;
  callId: string;
}
export interface GloomAgentResolveSuggestedPluginReferenceParams extends GloomAgentWorkspaceTarget {
  stableId: string;
  operationId: string;
  clientMode: "desktop-continuous" | "web-remote-replayable";
  deliveryKind: "desktop-continuous" | "web-remote-replayable";
}

// ---- 定时任务(automation)管理参数 ----

export interface GloomAgentCreateAutomationParams extends GloomAgentWorkspaceTarget {
  projectId?: string | null;
  title: string;
  cronExpr: string;
  relativeDelayMinutes?: number;
  prompt: string;
  modelSelection?: ModelSelection;
  mode?: string;
  recurring?: boolean;
  maxRuns?: number;
  endAt?: number;
  scheduleRule?: GloomAutomationScheduleRule;
}

export interface GloomAgentUpdateAutomationParams extends GloomAgentWorkspaceTarget {
  automationId: string;
  title?: string;
  cronExpr?: string;
  prompt?: string;
  modelSelection?: ModelSelection | null;
  mode?: string | null;
  recurring?: boolean;
  maxRuns?: number | null;
  endAt?: number | null;
  scheduleRule?: GloomAutomationScheduleRule | null;
  scheduleEditedByUser?: boolean;
}

export interface GloomAgentAutomationIdParams extends GloomAgentWorkspaceTarget {
  automationId: string;
}

export interface GloomAgentSetAutomationEnabledParams extends GloomAgentWorkspaceTarget {
  automationId: string;
  enabled: boolean;
}

export interface GloomAgentDeleteAutomationRunParams extends GloomAgentWorkspaceTarget {
  runId: string;
}
