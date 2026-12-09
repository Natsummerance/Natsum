import type { IRemoteBackend } from "@gloom/server/remote";
import type { IPromptAttachmentTransferService, PromptAttachmentStageParams } from "@gloom/services";
type AttachmentScope = Pick<PromptAttachmentStageParams, "workspacePath" | "workspaceIdentity" | "remoteSessionId">;
export type RemotePromptAttachmentTransferService = IPromptAttachmentTransferService & {
    dispose(): Promise<void>;
};
/** 只有 owning attachment 持有暂存记录；Source 业务服务与登录态保持远端权威。 */
export declare function createRemotePromptAttachmentTransferService(backend: Pick<IRemoteBackend, "exec" | "upload">, options?: {
    scope?: AttachmentScope;
    onJanitorError?: (error: unknown) => void;
}): RemotePromptAttachmentTransferService;
export {};
//# sourceMappingURL=promptAttachmentTransferService.d.ts.map