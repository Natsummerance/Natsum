import type { IRemoteBackend, RemoteUploadOptions } from "@gloom/server/remote";
import type { TraceId, GloomPromptAttachment } from "@gloom/shared";
export declare const REMOTE_PROMPT_ATTACHMENT_ROOT = "~/.gloom/tmp/prompt-attachments";
export interface RemotePromptAttachmentMaterializeInput {
    taskId?: string;
    content: string;
    traceId: TraceId | string;
    attachments?: GloomPromptAttachment[];
}
export interface RemotePromptAttachmentMaterializeResult {
    content: string;
    attachments?: GloomPromptAttachment[];
    uploadedCount: number;
}
export declare function materializeRemotePromptAttachments(input: RemotePromptAttachmentMaterializeInput, options: {
    backend: Pick<IRemoteBackend, "exec" | "upload">;
    uploadOptions?: RemoteUploadOptions;
}): Promise<RemotePromptAttachmentMaterializeResult>;
/** eager staging 删除入口；只允许操作附件私有根目录下的路径。 */
export declare function cleanupRemotePromptAttachment(backend: Pick<IRemoteBackend, "exec">, remotePath: string): Promise<void>;
/** host 重建后回收无 renderer 持有者的历史暂存附件。 */
export declare function cleanupStaleRemotePromptAttachments(backend: Pick<IRemoteBackend, "exec">, olderThanMinutes?: number): Promise<void>;
export declare function buildRemotePromptAttachmentPath(params: {
    filename: string;
    index: number;
    nonce?: string;
    root?: string;
    traceId: TraceId | string;
}): string;
//# sourceMappingURL=remotePromptAttachments.d.ts.map