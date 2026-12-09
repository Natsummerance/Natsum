import type { PluginSandboxRegisterRequestPayload } from "@gloom/shared/mcp-apps";
import type { PluginSandboxRegistrationBridge } from "./contract.js";
/** 请求/响应/关闭共享同一生命周期，入口不再维护第二处 pending Map。 */
export declare function createPluginSandboxRegistrationBridge(deps: {
    send(message: PluginSandboxRegisterRequestPayload & {
        type: "plugin-sandbox-register-request";
    }): void;
    createRequestId?: () => string;
}): PluginSandboxRegistrationBridge;
//# sourceMappingURL=index.d.ts.map