import { randomUUID } from "node:crypto";
import { providerProvisioningErrorCodeSchema, } from "@gloom/shared";
import { getProviderProvisioningSource, } from "@gloom/services/node";
const executors = new WeakMap();
/** Window Host 私有执行能力；不会随 ServiceCollection 暴露到 Renderer RPC。 */
export function getRemoteProviderProvisioningExecutor(services) {
    return executors.get(services);
}
export function registerRemoteProviderProvisioningExecutor(services, executor) {
    executors.set(services, executor);
}
export function createRemoteProviderProvisioningExecutor(options) {
    const syncLocalToRemote = async () => {
        const syncId = randomUUID();
        if (!options.source || !options.target) {
            return unsupportedResult(syncId, "Local/Remote Provider Provisioning capability 不可用");
        }
        let errorCode = "source-read-failed";
        try {
            const envelope = await options.source.read(syncId);
            errorCode = "target-call-failed";
            const { errorCode: remoteErrorCode, ...result } = await options.target.apply(envelope);
            // 成功结果不携带诊断字段，避免未知错误码使 Main 丢弃本已成功的回包。
            if (result.status === "applied" || result.status === "already-applied")
                return result;
            // 旧目标没有阶段码，任意远端也可能返回自由文本；只能透传本地 allowlist。
            const parsedCode = providerProvisioningErrorCodeSchema.safeParse(remoteErrorCode);
            return { ...result, errorCode: parsedCode.success ? parsedCode.data : "target-apply-failed" };
        }
        catch (error) {
            return {
                syncId,
                status: "failed",
                personalProviderCount: 0,
                credentialCount: 0,
                errorMessage: error instanceof Error ? error.message : String(error),
                errorCode,
                rolledBack: true,
            };
        }
    };
    return { syncLocalToRemote };
}
export function createRemoteProviderProvisioningExecutorFromWorkspace(options) {
    const source = options.sourceServices
        ? getProviderProvisioningSource(options.sourceServices)
        : undefined;
    const target = options.connectionServices.providerProvisioningTargetService;
    return createRemoteProviderProvisioningExecutor({ source, target });
}
function unsupportedResult(syncId, errorMessage) {
    return {
        syncId,
        status: "unsupported",
        personalProviderCount: 0,
        credentialCount: 0,
        errorMessage,
        errorCode: "capability-unavailable",
        rolledBack: false,
    };
}
//# sourceMappingURL=remoteProviderProvisioningService.js.map