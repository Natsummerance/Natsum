import type { IDisposable } from "@gloom/rpc";
import type { IGloomAgentService } from "@gloom/services";
import { type ProcessResourceRuntimeSurface } from "@gloom/shared";
export declare function registerHostMcpResourceTelemetry(options: {
    agentService: Pick<IGloomAgentService, "onDynamicMcpResourceSamples">;
    postMessage(message: unknown): void;
    runtimeSurface: ProcessResourceRuntimeSurface;
    environmentKey?: string;
}): IDisposable;
//# sourceMappingURL=hostMcpResourceTelemetry.d.ts.map