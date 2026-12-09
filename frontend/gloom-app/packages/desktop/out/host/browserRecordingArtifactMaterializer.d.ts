import type { IRemoteBackend } from "@gloom/server/remote";
import type { BrowserRecordingArtifact } from "@gloom/shared";
/**
 * main 只返回短期 WebM；Host 按当前 workspace authority 落盘。本地使用同目录 rename，远端
 * 复用已有 backend.upload，避免让远端 Agent 依赖 Desktop 临时路径。
 */
export declare function materializeBrowserRecordingArtifact(input: {
    artifact: BrowserRecordingArtifact;
    localPath: string;
    outputPath: string;
    workspacePath: string;
    remoteSessionId?: string;
    remoteBackend?: Pick<IRemoteBackend, "upload">;
}): Promise<BrowserRecordingArtifact>;
//# sourceMappingURL=browserRecordingArtifactMaterializer.d.ts.map