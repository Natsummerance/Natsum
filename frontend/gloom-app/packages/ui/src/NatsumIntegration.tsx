import { createContext, useContext, type ReactNode } from "react";
import type { GloomTaskListQuery, WindowHostControllerTaskListResult } from "@gloom/services";
import type { SettingsSectionId } from "@/lib/settingsNavigation.js";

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

/** Optional slots inside the original shell. Standalone Gloom continues using its own providers. */
export const NatsumIntegration = createContext<{
  conversationInline?: ReactNode;
  savedWorkflows?: ReactNode;
  workflowSupported?: boolean;
  conversationPage?: ReactNode;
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
  chatPresentation?: NatsumChatPresentation;
  turnUsage?: Record<string, NatsumTurnUsage>;
} | null>(null);

export function NatsumSettingsSlot({section, children}: {section: SettingsSectionId; children: ReactNode}) {
  const host = useContext(NatsumIntegration);
  const panel = host?.settings?.(section);
  if (!panel) return children;
  // The Natsum model, plugin and agent sections own the configured local services.
  // Gloom's other settings can share a page with additional workspace preferences.
  if (["usage", "mcp", "plugin", "subagents"].includes(section) || (section==="modelProvider"&&!host?.providerSettingsNative)) return panel;
  return <>{panel}{children}</>;
}
