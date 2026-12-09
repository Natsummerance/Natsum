import type { WindowHostControllerTaskRow, WindowHostTaskAddress } from "@gloom/shared/gloom-protocol-v4";
import type { IWindowControllerService, ProjectDisplayOrderKey, IGloomAgentService, IGloomTaskService, GloomTaskListWorkspaceScope } from "@gloom/services";
import { type WindowHostControllerSourceScope } from "./windowHostControllerProjection.js";
export interface ResolvedWindowHostControllerSource {
    scope: WindowHostControllerSourceScope;
    taskService?: IGloomTaskService;
    agentService?: IGloomAgentService;
    sourceAvailability: "online" | "offline";
}
/**
 * WindowHostControllerRuntime 是 Local Host 内的聚合权威。它不持久化数据；每次在线查询都从
 * 对应 source 的 tasks-index 重建投影，断连时只冻结最后一次成功的内存快照。
 */
export declare function createWindowHostControllerRuntime(options: {
    onRunStarted?: (run: import("@gloom/shared/web-remote-relay").MobilePushRun) => void;
    onNotification?: (event: import("@gloom/shared/web-remote-relay").MobilePushEvent) => void;
    createId: () => string;
    readHostTaskList: IGloomTaskService["listTaskList"];
    resolveSource: (scope: GloomTaskListWorkspaceScope) => ResolvedWindowHostControllerSource | null;
    onSourceError?: (scope: WindowHostControllerSourceScope, operation: "refresh" | "search", error: unknown) => void;
    onTasksArchivedOrDeleted?: (scope: WindowHostControllerSourceScope, taskIds: string[]) => void;
}): {
    service: any;
    createAttachmentService: (ownsUnreadSignals?: boolean, attachmentOptions?: {
        /** 只给桌面 attachment 传入；手机 attachment 不能改写桌面侧栏顺序。 */
        onProjectDisplayOrder?: (order: ProjectDisplayOrderKey[]) => void;
    }) => IWindowControllerService & {
        dispose(): void;
    };
    /** 手机项目树叠加实时交互：只读当前投影行，不触发 source 刷新。 */
    readTaskRows: () => WindowHostControllerTaskRow[];
    /** 投影行任一变化即回调；订阅时会立即收到一次快照回调。 */
    subscribeTaskRows: (onChange: () => void) => {
        dispose(): void;
    };
    replaceDisconnectedSource: (previousScope: WindowHostControllerSourceScope, resolved: ResolvedWindowHostControllerSource, transaction?: {
        canCommit?: () => boolean;
        rollbackOnFailure?: boolean;
    }) => Promise<void>;
    resolveTaskAddress(params: {
        taskId: string;
        workspacePath: string;
        workspaceIdentity?: string;
        attachmentScope?: import("@gloom/shared").WindowHostAttachmentScope;
        allowMissingTask?: boolean;
    }): Promise<WindowHostTaskAddress>;
    disconnectSource(scope: WindowHostControllerSourceScope): void;
    removeSource(scope: WindowHostControllerSourceScope): void;
    dispose(): void;
};
//# sourceMappingURL=windowHostControllerService.d.ts.map