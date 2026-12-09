export interface HostWorkspaceTaskContext {
    workspacePath: string;
    workspaceIdentity?: string;
}
export interface HostWorkspaceTaskCountEvent extends HostWorkspaceTaskContext {
    runningTaskCount: number;
}
export declare function createHostWorkspaceTaskTracker(report: (event: HostWorkspaceTaskCountEvent) => void): {
    begin: (taskId: string, context: HostWorkspaceTaskContext) => boolean;
    finish: (taskId: string, context: HostWorkspaceTaskContext) => void;
    getRunningTaskCount: (context: HostWorkspaceTaskContext) => number;
    getTotalRunningTaskCount: () => number;
    clearWorkspace: (context: HostWorkspaceTaskContext) => void;
};
//# sourceMappingURL=hostWorkspaceTaskTracker.d.ts.map