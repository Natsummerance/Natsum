interface HostMemoryDiagnosticsLogger {
    info(...args: unknown[]): void;
}
interface HostMemoryDiagnosticsTimerHandle {
    unref?(): void;
}
export interface StartHostMemoryDiagnosticsLogOptions {
    logger: HostMemoryDiagnosticsLogger;
    /** services 层的领域计数器（`collectServiceMemoryDiagnostics`）。 */
    collectCounters(): Record<string, number>;
    readMemoryUsage?: () => NodeJS.MemoryUsage;
    /**
     * 同一次 `memoryUsage()` 读数的第二个出口：资源遥测的 host 样本
     *
     * 与写盘门控无关——本地日志可能被门控跳过，遥测样本每 60 秒都要发；
     * 该回调抛错只丢遥测样本，不影响本地日志。
     */
    onMemoryUsage?: (memoryUsage: NodeJS.MemoryUsage) => void;
    now?: () => number;
    intervalMs?: number;
    timer?: {
        setInterval(callback: () => void, intervalMs: number): HostMemoryDiagnosticsTimerHandle;
        clearInterval(handle: HostMemoryDiagnosticsTimerHandle): void;
    };
}
export interface HostMemoryDiagnosticsLog {
    /** 立即采样一次（供测试与手动触发），返回是否写盘。 */
    sampleNow(): boolean;
    stop(): void;
}
/**
 * Local Host 进程自身的内存诊断日志。
 * 60s 采样、变化/心跳门控后写一行 `[memory] role=utility_host ...`，经既有 host logger
 * 转发到 Desktop 主日志；不新增 parentPort 消息类型。
 */
export declare function startHostMemoryDiagnosticsLog(options: StartHostMemoryDiagnosticsLogOptions): HostMemoryDiagnosticsLog;
export {};
//# sourceMappingURL=hostMemoryDiagnosticsLog.d.ts.map