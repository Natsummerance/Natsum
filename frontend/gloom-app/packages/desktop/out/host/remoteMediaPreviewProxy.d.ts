import { type Server, type ServerResponse } from "node:http";
import type { IFileService, IMediaPreviewService } from "@gloom/services";
import { type WindowHostAttachmentScope } from "@gloom/shared";
export { waitForDrainOrDisconnect } from "./remoteMediaPreviewProxyHelpers.js";
type RemoteScope = Extract<WindowHostAttachmentScope, {
    kind: "remote";
}>;
export interface RemoteMediaPreviewProxy {
    service: IMediaPreviewService;
    dispose(): Promise<void>;
}
export declare function createRemoteMediaPreviewProxy(options: {
    fileService: IFileService;
    scope: RemoteScope;
    maxFileBytes?: number;
    maxConcurrentRequests?: number;
    chunkBytes?: number;
    idleTtlMs?: number;
    ttlMs?: number;
    serverFactory?: () => Server;
    requestLimiter?: {
        tryAcquire(): boolean;
        release(): void;
        getState?(): {
            active: number;
            limit: number;
        };
    };
    logger?: {
        debug(message: string, metadata?: unknown): void;
        warn(message: string, metadata?: unknown): void;
    };
    writeChunk?: (response: ServerResponse, chunk: Buffer) => boolean;
}): RemoteMediaPreviewProxy;
//# sourceMappingURL=remoteMediaPreviewProxy.d.ts.map