import { type AutomationSessionCreateTelemetry } from "@gloom/shared";
/** 仅实际新建并完成首发 admission 的派发分支调用；不从恢复订阅推断创建。 */
export declare function reportHostSessionCreate(port: {
    postMessage(message: unknown): void;
} | null | undefined, input: {
    sessionId: string;
    messageId: string;
    /** Host 的当前界面语言；缺省才用 Intl。Main 的 TelemetryCore 发送时还会再按界面语言覆盖。 */
    clientLanguage?: string;
    source: AutomationSessionCreateTelemetry["eventExtraDetail"]["create_source"];
    workspaceIdentity?: string;
}): void;
//# sourceMappingURL=hostSessionCreateTelemetry.d.ts.map