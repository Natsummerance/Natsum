import type { StartupDiskSummary } from "@gloom/shared";
type Probe = (path: string) => Promise<{
    scope: string;
    availableBytes: number;
}>;
export declare class StartupDiskSampler {
    private readonly options;
    private readonly probe;
    private readonly scopes;
    private readonly sealed;
    private timer?;
    private busy;
    private stopped;
    constructor(options?: {
        probe?: Probe;
        onSample?: (summary: StartupDiskSummary[]) => void;
    });
    addPath(path: string): Promise<void>;
    sealBaseline(path: string): void;
    start(): void;
    sample(): Promise<void>;
    private record;
    snapshot(): StartupDiskSummary[];
    stop(): void;
}
export {};
//# sourceMappingURL=startupDiskSampler.d.ts.map