import type { IDisposable } from "@gloom/rpc";
import type { IGloomAgentService } from "@gloom/services";
import type { ProcessResourceRuntimeSurface } from "@gloom/shared";
interface RegisterHostAgentResourceTelemetryOptions {
    agentService: Pick<IGloomAgentService, "onDynamicProcessResourceSample">;
    postMessage(message: unknown): void;
    runtimeSurface: ProcessResourceRuntimeSurface;
    environmentKey?: string;
}
/**
 * CLI 资源样本的 Host 转发。
 *
 * Host 只做透传：样本的 lane 已由 services 在解析协议通知时按所属进程管理器打好，
 * heap / uptime / 运行机内存 / instanceToken 等新字段一并原样送给 main，
 * 由 main 决定角色归属与聚合。Host 不做任何统计，也不持有窗口。
 */
export declare function registerHostAgentResourceTelemetry(options: RegisterHostAgentResourceTelemetryOptions): IDisposable;
export {};
//# sourceMappingURL=hostAgentResourceTelemetry.d.ts.map