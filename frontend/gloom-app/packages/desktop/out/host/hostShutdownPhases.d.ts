export interface HostShutdownPhase {
    name: string;
    run: () => Promise<void>;
    timeoutMs?: number;
}
export interface HostShutdownResult {
    exitCode: 0 | 1;
    failedPhases: string[];
    timedOutPhases: string[];
}
interface HostShutdownPhaseOptions {
    phaseTimeoutMs: number;
    log: (message: string, details: Record<string, unknown>) => void;
}
export declare function runHostShutdownPhases(phases: HostShutdownPhase[], options: HostShutdownPhaseOptions): Promise<HostShutdownResult>;
export {};
//# sourceMappingURL=hostShutdownPhases.d.ts.map