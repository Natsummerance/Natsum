import type { IGloomAgentService } from "@gloom/services";
import { type ProcessResourceSampler } from "@gloom/services/node";
import { type HostResourceUsageSnapshotRequestMessage, type HostResourceUsageSnapshotResultResponse } from "@gloom/shared";
export interface CreateHostResourceUsageResponderOptions {
    getAgentService: () => Pick<IGloomAgentService, "collectLocalRuntimeChildProcesses"> | undefined;
    postMessage: (message: HostResourceUsageSnapshotResultResponse) => void;
    hostPid?: number;
    sampler?: ProcessResourceSampler;
    /** Host 直管的内置插件进程（如 Windows CUA Helper）：pid → 插件名 */
    getBuiltinPluginPids?: () => ReadonlyMap<number, string>;
    now?: () => number;
}
export interface HostResourceUsageResponder {
    handleRequest(message: HostResourceUsageSnapshotRequestMessage): Promise<void>;
    cancelRequest(requestId: string): void;
}
/**
 * 资源管理器 Host 侧响应器。
 * 只在 main 发来请求时采样一次：读整机进程表 → 向每个本地 Agent 要 MCP 子进程映射 → 按 Host 子树归属 → 回帖。
 * 最多执行一轮，不保存采样队列；关窗取消后不发布迟到结果。
 */
export declare function createHostResourceUsageResponder(options: CreateHostResourceUsageResponderOptions): HostResourceUsageResponder;
//# sourceMappingURL=hostResourceUsage.d.ts.map