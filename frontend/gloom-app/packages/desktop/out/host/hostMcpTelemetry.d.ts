import type { IDisposable } from "@gloom/rpc";
import type { IGloomAgentService } from "@gloom/services";
import type { ProcessResourceRuntimeSurface } from "@gloom/shared";
interface RegisterHostMcpTelemetryOptions {
    agentService: Pick<IGloomAgentService, "onDynamicMcpTelemetry">;
    postMessage(message: unknown): void;
    runtimeSurface: ProcessResourceRuntimeSurface;
}
export declare function registerHostMcpTelemetry(options: RegisterHostMcpTelemetryOptions): IDisposable;
export {};
//# sourceMappingURL=hostMcpTelemetry.d.ts.map