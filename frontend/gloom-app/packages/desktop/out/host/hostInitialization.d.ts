import type { HostApiNetworkTransport } from "@gloom/services/node";
export declare function initializeHostApiNetworkTransportOwner<T>(params: {
    transport: Pick<HostApiNetworkTransport, "disposeAndWait">;
    establishOwner: () => T;
    disposeTimeoutMs?: number;
    log: (message: string, details: Record<string, unknown>) => void;
}): Promise<T>;
//# sourceMappingURL=hostInitialization.d.ts.map