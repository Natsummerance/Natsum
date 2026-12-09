interface HostNetworkTelemetryParentPort {
    postMessage(message: unknown): void;
}
export declare function registerHostNetworkTelemetry(parentPort: HostNetworkTelemetryParentPort | null | undefined): void;
export declare function stopHostNetworkTelemetry(): void;
export {};
//# sourceMappingURL=hostNetworkTelemetry.d.ts.map