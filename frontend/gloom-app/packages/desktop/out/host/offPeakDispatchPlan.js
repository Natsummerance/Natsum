import { OffPeakPermanentDispatchError } from "@gloom/services/node";
export function resolveOffPeakDispatchKind(request) {
    if (request.conversationId?.trim())
        return "resume";
    if (request.sessionId?.trim())
        return "bound-first-run";
    return "init";
}
/** 绑定会话已被用户删除：重试无意义，permanent（否则会一直退避到票过期再重取号）。 */
export class OffPeakBoundSessionDeletedError extends OffPeakPermanentDispatchError {
    sessionId;
    constructor(sessionId) {
        super(`off-peak bound session was deleted: ${sessionId}`);
        this.sessionId = sessionId;
        this.name = "OffPeakBoundSessionDeletedError";
    }
}
/**
 * 绑定会话正在跑用户 turn：transient，交给调度器退避重试。
 * 必须在写入会话 mode 之前抛出——CLI 的 session/send 会以 -32010 拒绝，
 * 但 setMode 没有活跃 turn 检查，先写配置再撞忙会把用户会话悄悄切成任务的权限模式。
 */
export class OffPeakBoundSessionBusyError extends Error {
    sessionId;
    constructor(sessionId) {
        super(`off-peak bound session is busy: ${sessionId}`);
        this.sessionId = sessionId;
        this.name = "OffPeakBoundSessionBusyError";
    }
}
export function assertBoundSessionDispatchable(params) {
    if (params.deleted)
        throw new OffPeakBoundSessionDeletedError(params.sessionId);
    if (params.running)
        throw new OffPeakBoundSessionBusyError(params.sessionId);
}
//# sourceMappingURL=offPeakDispatchPlan.js.map