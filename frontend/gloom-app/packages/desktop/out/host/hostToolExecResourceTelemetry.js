import { HostResponseTypes } from "@gloom/shared";
export function registerHostToolExecResourceTelemetry(options) {
    return options.agentService.onDynamicToolExecResource()((sample) => {
        try {
            options.postMessage({
                type: HostResponseTypes.ToolExecResource,
                runtimeSurface: options.runtimeSurface,
                sample,
            });
        }
        catch {
            // main 退出或通道关闭只丢当前完成事实，不影响 Bash 生命周期。
        }
    });
}
//# sourceMappingURL=hostToolExecResourceTelemetry.js.map