import type { IFileService } from "@gloom/services";
interface RemoteWorkspaceIdentityInput {
    workspacePath: string;
    stableWorkspaceIdentity: string;
    legacyRouteHint?: string;
    signal?: AbortSignal;
}
export declare function prepareRemoteWorkspaceIdentity(fileService: Pick<IFileService, "readdir">, input: RemoteWorkspaceIdentityInput, bindWorkspaceIdentity?: (input: RemoteWorkspaceIdentityInput) => Promise<void>, options?: {
    timeoutMs?: number;
}): Promise<void>;
export {};
//# sourceMappingURL=remoteWorkspacePreparation.d.ts.map