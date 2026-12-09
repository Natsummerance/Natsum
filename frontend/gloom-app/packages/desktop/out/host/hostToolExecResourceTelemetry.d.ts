import type { IDisposable } from "@gloom/rpc";
import type { IGloomAgentService } from "@gloom/services";
import { type ProcessResourceRuntimeSurface } from "@gloom/shared";
export declare function registerHostToolExecResourceTelemetry(options: {
    agentService: Pick<IGloomAgentService, "onDynamicToolExecResource">;
    postMessage(message: unknown): void;
    runtimeSurface: ProcessResourceRuntimeSurface;
}): IDisposable;
//# sourceMappingURL=hostToolExecResourceTelemetry.d.ts.map