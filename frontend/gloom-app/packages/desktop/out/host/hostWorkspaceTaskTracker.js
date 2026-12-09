import { resolveWorkspaceKey } from "@gloom/shared";
export function createHostWorkspaceTaskTracker(report) {
    const entries = new Map();
    let totalRunningTaskCount = 0;
    function reportEntry(entry) {
        report({ ...entry.context, runningTaskCount: entry.activeTaskIds.size });
    }
    return {
        getRunningTaskCount(context) {
            return entries.get(resolveWorkspaceKey(context))?.activeTaskIds.size ?? 0;
        },
        getTotalRunningTaskCount() {
            return totalRunningTaskCount;
        },
        begin(taskId, context) {
            const workspaceKey = resolveWorkspaceKey(context);
            const entry = entries.get(workspaceKey) ?? {
                context,
                activeTaskIds: new Set(),
            };
            if (entry.activeTaskIds.has(taskId)) {
                return false;
            }
            entry.activeTaskIds.add(taskId);
            totalRunningTaskCount += 1;
            entries.set(workspaceKey, entry);
            reportEntry(entry);
            return true;
        },
        finish(taskId, context) {
            const workspaceKey = resolveWorkspaceKey(context);
            const entry = entries.get(workspaceKey);
            if (!entry?.activeTaskIds.delete(taskId)) {
                return;
            }
            totalRunningTaskCount = Math.max(0, totalRunningTaskCount - 1);
            if (entry.activeTaskIds.size === 0) {
                entries.delete(workspaceKey);
            }
            // sendPrompt resolve 只是 ACK，不能代表 Agent 已空闲。计数只由 task ready
            // 事件结束，避免共享 WSL Host 在关闭 workspace 时误杀仍在执行工具的 Agent。
            reportEntry(entry);
        },
        clearWorkspace(context) {
            const workspaceKey = resolveWorkspaceKey(context);
            const entry = entries.get(workspaceKey);
            if (!entry) {
                return;
            }
            entries.delete(workspaceKey);
            totalRunningTaskCount = Math.max(0, totalRunningTaskCount - entry.activeTaskIds.size);
            entry.activeTaskIds.clear();
            reportEntry(entry);
        },
    };
}
//# sourceMappingURL=hostWorkspaceTaskTracker.js.map