import { createMemorySampleWriteGate, formatMemorySampleLine, MEMORY_SAMPLE_INTERVAL_MS, memoryUsageToSampleFields, } from "@gloom/shared";
/**
 * Local Host 进程自身的内存诊断日志。
 * 60s 采样、变化/心跳门控后写一行 `[memory] role=utility_host ...`，经既有 host logger
 * 转发到 Desktop 主日志；不新增 parentPort 消息类型。
 */
export function startHostMemoryDiagnosticsLog(options) {
    const readMemoryUsage = options.readMemoryUsage ?? (() => process.memoryUsage());
    const now = options.now ?? (() => Date.now());
    const timer = options.timer ?? {
        setInterval: (callback, intervalMs) => setInterval(callback, intervalMs),
        clearInterval: (handle) => clearInterval(handle),
    };
    const gate = createMemorySampleWriteGate();
    const sampleNow = () => {
        let memoryUsage;
        try {
            memoryUsage = readMemoryUsage();
        }
        catch {
            // 读数失败时两个出口都没有事实可用，只丢当前样本。
            return false;
        }
        try {
            options.onMemoryUsage?.(memoryUsage);
        }
        catch {
            // 遥测出口失败只丢当前样本，本地诊断日志照写。
        }
        try {
            const sample = {
                role: "utility_host",
                ...memoryUsageToSampleFields(memoryUsage),
                counters: options.collectCounters(),
            };
            const reason = gate.evaluate(sample, now());
            if (!reason) {
                return false;
            }
            options.logger.info(formatMemorySampleLine(sample, reason));
            return true;
        }
        catch {
            // 诊断采样失败只丢当前样本，不能影响 Host 服务。
            return false;
        }
    };
    let handle = timer.setInterval(sampleNow, options.intervalMs ?? MEMORY_SAMPLE_INTERVAL_MS);
    try {
        handle.unref?.();
    }
    catch {
        // unref 不可用时仍保留 handle 供 stop 回收。
    }
    return {
        sampleNow,
        stop() {
            if (!handle) {
                return;
            }
            const current = handle;
            handle = undefined;
            timer.clearInterval(current);
        },
    };
}
//# sourceMappingURL=hostMemoryDiagnosticsLog.js.map