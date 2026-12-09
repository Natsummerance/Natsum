import type { IDisposable } from "@gloom/rpc";
import type { IGloomAgentService } from "@gloom/services";
import type { ProcessResourceRuntimeSurface } from "@gloom/shared";
import { HostResponseTypes } from "@gloom/shared";

interface RegisterHostMcpTelemetryOptions {
  agentService: Pick<IGloomAgentService, "onDynamicMcpTelemetry">;
  postMessage(message: unknown): void;
  runtimeSurface: ProcessResourceRuntimeSurface;
}

export function registerHostMcpTelemetry(options: RegisterHostMcpTelemetryOptions): IDisposable {
  return options.agentService.onDynamicMcpTelemetry()((event) => {
    try {
      options.postMessage({
        type: HostResponseTypes.McpTelemetry,
        runtimeSurface: options.runtimeSurface,
        event,
      });
    } catch {
      // main 已退出或 IPC 不可用时只丢当前遥测，不影响 MCP 生命周期。
    }
  });
}
