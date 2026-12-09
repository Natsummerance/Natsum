import { HostResponseTypes } from "@gloom/shared";
export function registerHostMcpTelemetry(options) {
    return options.agentService.onDynamicMcpTelemetry()((event) => {
        try {
            options.postMessage({
                type: HostResponseTypes.McpTelemetry,
                runtimeSurface: options.runtimeSurface,
                event,
            });
        }
        catch {
            // main 已退出或 IPC 不可用时只丢当前遥测，不影响 MCP 生命周期。
        }
    });
}
//# sourceMappingURL=hostMcpTelemetry.js.map