import { type ProviderProvisioningResult } from "@gloom/shared";
import type { IProviderProvisioningTargetService, IServiceAccessor } from "@gloom/services";
import { type ProviderProvisioningSource } from "@gloom/services/node";
import type { ServiceCollection } from "@gloom/services";
export interface RemoteProviderProvisioningExecutor {
    syncLocalToRemote(): Promise<ProviderProvisioningResult>;
}
/** Window Host 私有执行能力；不会随 ServiceCollection 暴露到 Renderer RPC。 */
export declare function getRemoteProviderProvisioningExecutor(services: ServiceCollection): RemoteProviderProvisioningExecutor | undefined;
export declare function registerRemoteProviderProvisioningExecutor(services: ServiceCollection, executor: RemoteProviderProvisioningExecutor): void;
export declare function createRemoteProviderProvisioningExecutor(options: {
    source?: ProviderProvisioningSource;
    target?: IProviderProvisioningTargetService;
}): RemoteProviderProvisioningExecutor;
export declare function createRemoteProviderProvisioningExecutorFromWorkspace(options: {
    connectionServices: IServiceAccessor;
    sourceServices?: ServiceCollection;
}): RemoteProviderProvisioningExecutor;
//# sourceMappingURL=remoteProviderProvisioningService.d.ts.map