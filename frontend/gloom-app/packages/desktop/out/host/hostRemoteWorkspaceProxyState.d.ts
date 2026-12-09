import type { IDisposable } from "@gloom/rpc";
export interface HostRemoteTaskMeta {
    taskId: string;
    traceId: string;
    workspacePath: string;
    workspaceIdentity?: string;
}
export interface HostRemoteWorkspaceContext {
    workspacePath: string;
    workspaceIdentity?: string;
}
/**
 * 保存 shared remote Host 代理层持有的 workspace 资源。
 *
 * dedicated Host 会随 tab 退出，历史 task meta 和事件监听可由进程整体回收；
 * WSL Host Pool 会跨 workspace 复用，必须按 workspace 主动清理，否则引用会随 Host 寿命持续增长。
 */
export declare function createHostRemoteWorkspaceProxyState(): {
    rememberTaskMeta: (meta: HostRemoteTaskMeta) => void;
    getTaskMeta: (taskId: string) => HostRemoteTaskMeta | undefined;
    ensureWorkspaceSubscription: (context: HostRemoteWorkspaceContext, subscribe: () => IDisposable) => boolean;
    trackTaskReady: (taskId: string, context: HostRemoteWorkspaceContext, subscribe: (listener: () => void) => IDisposable, onReady: () => void) => void;
    disposeTaskReadySubscription: (taskId: string) => void;
    clearWorkspace: (context: HostRemoteWorkspaceContext) => void;
};
//# sourceMappingURL=hostRemoteWorkspaceProxyState.d.ts.map