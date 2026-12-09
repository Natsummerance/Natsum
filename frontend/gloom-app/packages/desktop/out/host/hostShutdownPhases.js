export async function runHostShutdownPhases(phases, options) {
    const failedPhases = [];
    const timedOutPhases = [];
    for (const phase of phases) {
        const startedAt = Date.now();
        const timeoutMs = Math.max(phase.timeoutMs ?? options.phaseTimeoutMs, 0);
        let timeout;
        const operation = phase.run().then(() => ({ kind: "completed" }), (error) => ({ kind: "failed", error }));
        const deadline = new Promise((resolve) => {
            timeout = setTimeout(() => resolve({ kind: "timed-out" }), timeoutMs);
        });
        const result = await Promise.race([operation, deadline]);
        if (timeout) {
            clearTimeout(timeout);
        }
        if (result.kind === "timed-out") {
            timedOutPhases.push(phase.name);
            options.log("host shutdown phase timed out", {
                elapsedMs: Date.now() - startedAt,
                phase: phase.name,
                timeoutMs,
            });
            continue;
        }
        if (result.kind === "failed") {
            failedPhases.push(phase.name);
            options.log("host shutdown phase failed", {
                elapsedMs: Date.now() - startedAt,
                error: result.error,
                phase: phase.name,
            });
        }
    }
    return {
        exitCode: failedPhases.length > 0 || timedOutPhases.length > 0 ? 1 : 0,
        failedPhases,
        timedOutPhases,
    };
}
//# sourceMappingURL=hostShutdownPhases.js.map