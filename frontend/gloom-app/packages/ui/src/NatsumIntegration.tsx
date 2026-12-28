import { createContext, useContext, type ReactNode } from "react";
import type { GloomTaskListQuery, WindowHostControllerTaskListResult } from "@gloom/services";
import type { SettingsSectionId } from "@/lib/settingsNavigation.js";

export type NatsumSubagent = Pick<import("./v4/NatsumConversation.js").LocalSnapshot,"sessionId"|"rows"|"phase">;
export type ReadNatsumSubagent = (params: {
  workspacePath:string; parentSessionId:string; childSessionId:string;
}, signal:AbortSignal) => Promise<NatsumSubagent>;

export interface NatsumChatPresentation {
  mode: "compact" | "standard" | "detailed" | "verbose";
  collapseTiming: "completion" | "next-input";
  foldedReplies: "all" | "final";
  foldCompletedTurns: boolean;
  stepGrouping: "collapsed" | "history" | "none";
  liveProcessDetail: boolean;
  settledReasoningPreview: boolean;
  programCallsOpen: boolean;
  performanceUsage: "compact" | "detailed";
  /** 只保存当前会话手动切换的工作段，实时行转入虚拟列表时复用。 */
  workDisclosure?: Map<string, boolean>;
}
export interface NatsumTurnUsage {
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens?: number;
}

export interface NatsumTaskList {
  listTaskList(query: GloomTaskListQuery): Promise<WindowHostControllerTaskListResult>;
  subscribe(listener: () => void): () => void;
  getRevision(): number;
}

/** cc-switch 式内置内核供应商切换：list/switch 契约与 /v1/natsum/cc-switch 一致。 */
export interface NatsumCcSwitchProvider {
  id: string;
  name: string;
  kind: "builtin-relay" | "builtin-official" | "custom";
  baseUrl?: string;
}
export interface NatsumCcSwitchKernel {
  id: string;
  name: string;
  providers: NatsumCcSwitchProvider[];
  selected: string;
  defaultProvider: string;
}
export interface NatsumCcSwitchState {
  kernels: NatsumCcSwitchKernel[];
  relayBaseUrl: string;
}
export interface NatsumCcSwitchService {
  list(): Promise<NatsumCcSwitchState>;
  switch(kernel: string, provider: string): Promise<NatsumCcSwitchState>;
}

/** 输入框＋菜单里的会话级动作（计划模式、会话目标、工作流面板等）；状态由宿主订阅真实投影。 */
export interface NatsumComposerSessionAction {
  id: string;
  label: string;
  /** 勾选项显示已启用标记（计划模式开启态）。 */
  checked?: boolean;
  disabled?: boolean;
  icon?: ReactNode;
  onSelect: () => void;
}

/** 模型选择下拉底部的协作选项（多智能体协作等），结构与 ModelSelectFooterAction 一致。 */
export interface NatsumModelSelectionFooterAction {
  key: string;
  label: string;
  tooltip?: string;
  selected?: boolean;
  disabled?: boolean;
  onSelect?: () => void;
}

/** Optional slots inside the original shell. Standalone Gloom continues using its own providers. */
export type StorageKey = "application" | "data" | "plugins";
export type StorageView = {
  available?: boolean;
  error?: string;
  current?: Record<StorageKey, string>;
  next?: Record<StorageKey, string>;
  edited?: StorageKey[];
};
export type StorageControl = (
  action: "get" | "pick" | "undo" | "apply",
  key?: StorageKey,
) => Promise<StorageView | undefined>;

export const NatsumIntegration = createContext<{
  desktopStorage?: StorageControl;
  /** Gloom 拥有标签、输入框及时间线。宿主仅为该标签装配独立的本地会话和模型。 */
  renderSelectionSideChat?: (parentId:string, childId:string, onUnavailable:()=>void, pane:ReactNode)=>ReactNode;
  conversationInline?: ReactNode;
  workflows?: {
    importDefinition(workspace:string,file:File):Promise<void>;
    inspect(workspace:string,name:string,scope:string):Promise<{digest:string;reads:boolean;commands:string[];requiresCommandConfirmation?:boolean}>;
    launch(workspace:string,request:{name:string;scope:string;args:Record<string,unknown>},
      consent:{digest:string;allowWorkspace:boolean;allowCommands:boolean;autoCommands?:boolean}):Promise<{sessionId:string;runId:string;toolCallId:string}>;
  };
  workflowSupported?: boolean;
  conversationPage?: ReactNode;
  /** Only supplied for sessions with a real Dumps team board. */
  openTeam?: () => void;
  readSubagent?: ReadNatsumSubagent;
  /** 会话框顶行视图切换（对话/轨迹/统计）；与顶行右端图标共用同一行。 */
  conversationViewTabs?: ReactNode;
  /** 输入框＋菜单的会话级动作（计划模式等）；计划标识只随 composer 内 ConversationBadges 显示。 */
  siteBilling?: {
    catalog(): Promise<import("./settings/AccountSettingsSection.js").RechargeValue>;
    checkout(planId:string): Promise<unknown>;
    submit(orderId:string,reference:string): Promise<unknown>;
  };
  composerSessionActions?: NatsumComposerSessionAction[];
  /** 缺省为当前选中的闲时内核。定时任务固定传 auto。 */
  taskModeSupported?: (mode:string,executor?:string)=>boolean;
  /** 模型选择下拉的协作选项（多智能体协作），不放 footer。 */
  modelSelectionFooterActions?: readonly NatsumModelSelectionFooterAction[];
  localProject?: {root:string;tree:ReactNode};
  openWorkspace?: (root:string, sessionId?:string) => Promise<void>;
  providerSettingsNative?:boolean;
  terminal?: ReactNode;
  changes?: ReactNode;
  composerPermission?: ReactNode;
  composerTools?: ReactNode;
  composerStats?: ReactNode;
  taskList?: NatsumTaskList;
  username?: string;
  nativeGloomPlugins?: boolean;
  settingsAvailability?: Partial<Record<SettingsSectionId,boolean>>;
  showAccount?: () => void;
  openPlugins?: () => void;
  settings?: (section: SettingsSectionId) => ReactNode;
  ccSwitch?: NatsumCcSwitchService;
  computerControl?: (action?: boolean | "accessibility" | "screen_recording") => Promise<{
    enabled: boolean;
    available: boolean;
    platform?: "darwin" | "win32";
    reason?: string;
    accessibility?: string;
    screenRecording?: string;
  }>;
  browserResearch?: (enabled?: boolean) => Promise<boolean>;
  /**
   * 本机供应商面板（oMLX / DeekSuck 等）：由宿主渲染后内嵌进模型设置分区，
   * 与自定义供应商管理合成同一个组件。本机服务的配置归服务自身（如 oMLX settings.json），
   * 面板不显示地址/端点类冗余字段。缺席时模型设置只呈现自定义供应商管理。
   */
  localModelProviders?: ReactNode;
  chatPresentation?: NatsumChatPresentation;
  turnUsage?: Record<string, NatsumTurnUsage>;
  /** 轮尾用量胶囊：宿主用 DSH 用量统计组件按 turnId 渲染；缺席时回退安静文本。 */
  turnUsagePill?: (turnId: string) => ReactNode;
} | null>(null);

export function NatsumSettingsSlot({section, children}: {section: SettingsSectionId; children: ReactNode}) {
  const host = useContext(NatsumIntegration);
  const panel = host?.settings?.(section);
  if (!panel) return children;
  // The Natsum model, plugin and mcp sections own the configured local services.
  // Gloom's other settings can share a page with additional workspace preferences.
  // 子智能体分区是追加式：宿主只补「协作限制」原生行，下方保留原生 SubagentsSection。
  if (["usage", "mcp", "plugin"].includes(section) || (section==="modelProvider"&&!host?.providerSettingsNative)) return panel;
  return <>{panel}{children}</>;
}
