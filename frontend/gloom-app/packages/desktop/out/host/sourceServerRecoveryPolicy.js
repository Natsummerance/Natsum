export function isSourceServerAutomaticRecoveryTerminalState(state) {
    return (state?.state === "needs-install" ||
        state?.state === "needs-upgrade" ||
        state?.state === "identity-change-pending" ||
        (state?.state === "failed" && state.retryable === false));
}
export function createSourceServerRecoveryCloseEvent(state) {
    if (state.state !== "retrying" &&
        state.state !== "offline" &&
        !isSourceServerAutomaticRecoveryTerminalState(state)) {
        return undefined;
    }
    return {
        exitCode: null,
        signal: null,
        recoverable: state.state === "retrying",
        ...(state.error ? { error: state.error } : {}),
        ...(state.recoveryAttempt ? { recoveryAttempt: state.recoveryAttempt } : {}),
        ...(state.recoveryLimit ? { recoveryLimit: state.recoveryLimit } : {}),
        ...(state.recoveryBudgetExhausted !== undefined
            ? { recoveryBudgetExhausted: state.recoveryBudgetExhausted }
            : {}),
        ...(state.errorCode ? { reasonCode: state.errorCode } : {}),
        ...(state.retryable !== undefined ? { retryable: state.retryable } : {}),
    };
}
//# sourceMappingURL=sourceServerRecoveryPolicy.js.map