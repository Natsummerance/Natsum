import type { AppControlDiscoverySource, AppControlDiscoverySourceResolverOptions } from "#src/app-control-navigation/discovery-contract.js";
export type { AppControlDiscoverySource, AppControlDiscoveryRegisteredSource, AppControlDiscoveryManagedSource, AppControlDiscoverySourceResolverOptions, } from "#src/app-control-navigation/discovery-contract.js";
export { createAppControlNavigationBridge } from "#src/app-control-navigation/hostBridge.js";
export { appNavigationResultMessageSchema } from "#src/app-control-navigation/contract.js";
export declare function createAppControlDiscoverySourceResolver(options: AppControlDiscoverySourceResolverOptions): (hostId: string) => Promise<AppControlDiscoverySource>;
//# sourceMappingURL=host.d.ts.map