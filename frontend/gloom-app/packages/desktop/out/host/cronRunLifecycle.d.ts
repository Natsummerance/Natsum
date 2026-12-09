import type { GloomAutomationRunOutcome, GloomAutomationTrigger } from "@gloom/shared";
export interface CronRunLifecycleRepo {
    ensureRunClaimed(params: {
        runId: string;
        automationId: string;
        workspaceKey: string;
        scheduledAt: number | null;
        trigger: GloomAutomationTrigger;
    }): Promise<void>;
    markRunOutcome(runId: string, outcome: GloomAutomationRunOutcome, error?: string): Promise<void>;
    markRunDispatch(params: {
        runId: string;
        dispatchStatus: "failed_to_dispatch";
        error: string;
    }): Promise<void>;
    touchManualClaim(automationId: string, workspaceKey: string): Promise<void>;
    releaseManualClaim(automationId: string, workspaceKey: string): Promise<void>;
}
export interface CronRunLifecycleIdentity {
    runId: string;
    automationId: string;
    workspaceKey: string;
    scheduledAt: number | null;
    trigger: GloomAutomationTrigger;
}
type LogWarn = (message: string, error: unknown) => void;
export declare function startManualClaimHeartbeat(params: Pick<CronRunLifecycleIdentity, "automationId" | "runId" | "workspaceKey"> & {
    repo: Pick<CronRunLifecycleRepo, "touchManualClaim">;
    logWarn: LogWarn;
    intervalMs?: number;
}): {
    dispose(): void;
};
export declare function recordCronRunOutcomeBestEffort(params: CronRunLifecycleIdentity & {
    repo: CronRunLifecycleRepo;
    outcome: GloomAutomationRunOutcome;
    error?: string;
    logWarn: LogWarn;
}): Promise<void>;
export declare function releaseManualClaimBestEffort(params: Pick<CronRunLifecycleIdentity, "automationId" | "runId" | "workspaceKey"> & {
    repo: Pick<CronRunLifecycleRepo, "releaseManualClaim">;
    logWarn: LogWarn;
}): Promise<void>;
/** 派发失败清理永不覆盖调用方持有的原始 dispatch error。 */
export declare function settleManualDispatchFailureBestEffort(params: CronRunLifecycleIdentity & {
    repo: CronRunLifecycleRepo;
    dispatchError: unknown;
    logWarn: LogWarn;
}): Promise<void>;
/** manual claim 覆盖 queue 等待和 turn 执行，只能在真实终态后释放。 */
export declare function settleCronRunTerminalOutcome(params: CronRunLifecycleIdentity & {
    repo: CronRunLifecycleRepo;
    outcome: Exclude<GloomAutomationRunOutcome, "running">;
    error?: string;
    logWarn: LogWarn;
}): Promise<void>;
export {};
//# sourceMappingURL=cronRunLifecycle.d.ts.map