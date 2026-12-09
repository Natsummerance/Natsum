import { type MobilePushEvent } from "@gloom/shared/web-remote-relay";
import { type IGloomAgentService } from "@gloom/services";
import { type SessionSummary } from "@gloom/shared/gloom-protocol-v4";
type SessionsIndexAgentService = Pick<IGloomAgentService, "subscribeSessionsIndexV4" | "resyncSessionsIndexV4" | "unsubscribeSessionsIndexV4" | "onDynamicSessionsIndexFrame" | "onAgentRuntimeRestarted"> & Partial<Pick<IGloomAgentService, "onAgentRuntimeLifecycle">>;
export interface WindowHostSessionsIndexObserver {
    start(): Promise<void>;
    dispose(): void;
}
/**
 * Window Host 的被动 sessions-index 观察器。它只使用 existing-only，缺少 runtime 时保持
 * dormant；ACK 前 physical wire 有界暂存，避免初始 snapshot 早于 RPC response 时丢失。
 */
export declare function createWindowHostSessionsIndexObserver(options: {
    agentService: SessionsIndexAgentService;
    target: {
        workspacePath: string;
        workspaceIdentity?: string;
    };
    onSessionsChange: (sessions: SessionSummary[]) => void;
    onRunStarted?: (run: import("@gloom/shared/web-remote-relay").MobilePushRun) => void;
    onNotification?: (event: MobilePushEvent) => void;
    onError?: (error: unknown) => void;
}): WindowHostSessionsIndexObserver;
export {};
//# sourceMappingURL=windowHostSessionsIndexObserver.d.ts.map