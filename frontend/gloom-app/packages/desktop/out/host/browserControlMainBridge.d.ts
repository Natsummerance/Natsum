import { HostResponseTypes } from "@gloom/shared";
import type { BrowserBackendDescriptor, BrowserClientMode, BrowserCommand, BrowserCommandResult, BrowserRecordingArtifact, BrowserUseDefaultBrowser } from "@gloom/shared";
/**
 * host↔main browser 执行桥。host 侧把一条命令经 parentPort 发给 main（WebContentsView+CDP 执行），
 * 按 requestId 关联回传结果。仿 createFullFeedbackLogArchiveViaMain 的 pending map 模式。
 *
 * 设计成可注入 postMessage + 无全局依赖，便于单测（假 parentPort）。
 */
export interface BrowserExecuteRequestMessage {
    type: typeof HostResponseTypes.BrowserExecuteRequest;
    requestId: string;
    browserId: string;
    browserGeneration: number;
    controlScopeId?: string;
    sessionId: string;
    turnId?: string;
    workspaceKey: string;
    workspacePath: string;
    workspaceIdentity?: string;
    remoteSessionId?: string;
    clientMode: BrowserClientMode;
    sessionContext: "live" | "cached";
    command: BrowserCommand;
}
export interface BrowserExecuteResultMessage {
    requestId: string;
    result: BrowserCommandResult;
}
export interface BrowserControlMainBridge {
    list(): Promise<BrowserBackendDescriptor[]>;
    execute(input: {
        requestId?: string;
        browserId?: string;
        browserGeneration?: number;
        controlScopeId?: string;
        sessionId: string;
        turnId?: string;
        workspaceKey?: string;
        workspacePath?: string;
        workspaceIdentity?: string;
        remoteSessionId?: string;
        clientMode?: BrowserClientMode;
        sessionContext?: "live" | "cached";
        command: BrowserCommand;
    }): Promise<BrowserCommandResult>;
    /** main 回传结果时由 host 消息分派调用。 */
    handleResult(message: BrowserExecuteResultMessage): Promise<void>;
    dispose(): void;
}
export declare function createBrowserControlMainBridge(deps: {
    getBackendIdentity: () => {
        id: string;
        generation: number;
    } | undefined;
    /** Main 推送的 Chrome 扩展 backend 快照；它们与 IAB 并列出现在 discovery 里。 */
    getExtensionBackends?: () => BrowserBackendDescriptor[];
    /** 本机设置「默认浏览器」；每次 discovery 现读，不缓存。 */
    getDefaultBrowser?: () => Promise<BrowserUseDefaultBrowser | undefined>;
    postToMain: (message: BrowserExecuteRequestMessage) => void;
    timeoutMs?: number;
    materializeRecording?(input: {
        artifact: BrowserRecordingArtifact;
        localPath: string;
        outputPath: string;
        workspacePath: string;
        workspaceIdentity?: string;
        remoteSessionId?: string;
    }): Promise<BrowserRecordingArtifact>;
}): BrowserControlMainBridge;
//# sourceMappingURL=browserControlMainBridge.d.ts.map