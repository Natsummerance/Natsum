export interface HostUncaughtExceptionGuardOptions {
    onRecovered: (error: Error, origin: NodeJS.UncaughtExceptionOrigin) => void;
    onFatal: (error: Error, origin: NodeJS.UncaughtExceptionOrigin) => void;
}
export declare function isRecoverableHostAllocationError(error: unknown): error is RangeError;
export declare function createHostUncaughtExceptionHandler({ onRecovered, onFatal, }: HostUncaughtExceptionGuardOptions): (error: Error, origin: NodeJS.UncaughtExceptionOrigin) => void;
//# sourceMappingURL=hostUncaughtExceptionGuard.d.ts.map