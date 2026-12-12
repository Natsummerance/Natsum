declare module "@natsum/dumps-workspace" {
  import type { ReactElement } from "react";
  interface Entry { name: string; path: string; type: "file" | "directory" }
  interface FileService { readdir(params: {path: string; includeHidden?: boolean}): Promise<Entry[]> }
  export function DumpsWorkspaceTree(props: { root?: string; service?: FileService; onOpen?: (entry: Entry) => void }): ReactElement;
}
declare module "@natsum/dumps-plugins" {
  export function ConversationMenu(props:{adapter:ReturnType<typeof import("./natsum-modes.js").createModes>["adapter"];planAvailable:boolean;goalAvailable:boolean;teamAvailable:boolean;workflowAvailable:boolean;recordsAvailable:boolean;onPlan():void;onGoal():void;onWorkflow():void;onRecords():void}):import("react").ReactElement;
  export function ConversationTeam(props: {adapter: ReturnType<typeof import("./natsum-modes.js").createModes>["adapter"]}): import("react").ReactElement;
  export function ConversationBadges(props: {adapter: ReturnType<typeof import("./natsum-modes.js").createModes>["adapter"];plan:boolean;goal:boolean}): import("react").ReactElement;
  export function ComposerPermission(props: {adapter: ReturnType<typeof import("./natsum-modes.js").createModes>["adapter"]}): import("react").ReactElement;
  export function DumpsPluginSurface(props: {
    connected: boolean; sessionId?: string; turns?: readonly import("./natsum-chat.js").LocalTurn[];
    modeAdapter: ReturnType<typeof import("./natsum-modes.js").createModes>["adapter"];
    enabled: Record<string, boolean>; onNativeGoalStatus?(value: string): void;
  }): import("react").ReactElement;
}
declare module "@natsum/dumps-manager" {
  export function DumpsPluginManager(props: {
    plugins: { id: string; name: string; description: string; enabled: boolean; busy?: boolean }[];
    onSetEnabled(id: string, enabled: boolean): Promise<boolean>;
  }): import("react").ReactElement;
}
declare module "@natsum/dumps-settings" {
  export function DumpsPermissionDefaults(props: {source: {
    getCatalog(): {options:{value:string;name:string}[];defaultOptions:{value:string;name:string}[];defaultPreset:string};
    subscribe(listener: () => void): () => void;
    request(action: string, args: unknown[]): Promise<unknown>;
  }}): import("react").ReactElement | null;
  export function DumpsTerminal(props: {call(params: object): Promise<{id: string; data: string; exited: boolean}>}): import("react").ReactElement;
  export interface DumpsChatPreferences {
    transcriptView: "compact" | "standard" | "detailed" | "verbose";
    collapseTiming: "completion" | "next-input";
    foldedReplies: "all" | "final";
    performanceUsage: "compact" | "detailed";
  }
  export const defaultDumpsChatPreferences: DumpsChatPreferences;
  export function DumpsChatSettings(props: {value: DumpsChatPreferences; onChange(patch: Partial<DumpsChatPreferences>): void}): import("react").ReactElement;
  export function getDumpsPresentationPolicy(value: DumpsChatPreferences): {
    mode: DumpsChatPreferences["transcriptView"]; collapseTiming: DumpsChatPreferences["collapseTiming"];
    foldedReplies: DumpsChatPreferences["foldedReplies"]; foldCompletedTurns: boolean;
    stepGrouping: "collapsed" | "history" | "none"; liveProcessDetail: boolean;
    settledReasoningPreview: boolean; programCallsOpen: boolean;
  };
  export function createDumpsScopes(adapter: ReturnType<typeof import("./natsum-preferences.js").createPreferences>["adapter"]): unknown;
  export function DumpsSettingsSurface(props: {
    models: readonly import("./natsum-model-service.js").NatsumModel[]; scopes: unknown; section: "agentLoop" | "shell" | "subagentLimits";
  }): import("react").ReactElement;
}

declare module "@natsum/dumps-performance" {
  type Turn = import("./natsum-chat.js").LocalTurn;
  export function projectPerformance(turns: readonly Turn[]): { sessionStats: Record<string,number>; tokenUsage: Record<string,number|boolean> };
  export function lastContext(turn: Turn | undefined, catalog: readonly { id: string; contextWindow?: number }[]): { pressureTokens: number; contextWindow: number } | undefined;
  export function DumpsComposerStats(props: {
    chat: ReturnType<typeof import("./natsum-chat.js").createChat>["chat"];
    mode: "compact" | "detailed";
    catalog?: readonly {id: string; contextWindow?: number}[];
  }): import("react").ReactElement | null;
  // 轮尾用量胶囊与聚合翻译：实际导出见 dumps-bridge/src/composer-performance.tsx
  // （UsagePill 来自 ComposerStatsPills.tsx）。ambient 声明与实际模块保持同形。
  export function UsagePill(props: {
    usage: Record<string, number | boolean>;
    turn?: boolean;
    mode: "compact" | "detailed";
    t: (key: string, fields?: Record<string, string | number>) => string;
  }): import("react").ReactElement | null;
  export const dumpsStatsTranslate: (key: string, fields?: Record<string, string | number>) => string;
}
