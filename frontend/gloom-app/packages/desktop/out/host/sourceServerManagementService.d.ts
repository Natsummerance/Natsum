import { type Event } from "@gloom/rpc";
import { type SourceServerConnectionStateSnapshot, type ConnectionProfile, type RemoteTarget, type SourceServerOperationLog, type SourceServerRunningTasksResult } from "@gloom/shared";
import type { SourceServerDirectorySnapshot, SourceServerReconnectCandidate } from "./sourceServerDirectory.js";
import type { ManagedSourceServerConnection, SourceServerConnectionManagerOptions, ConnectSourceServerOptions } from "./sourceServerConnectionManager.js";
import type { ISourceServerManagementService, UpdateConnectionProfileInput } from "@gloom/services";
interface SourceServerManagementDirectory {
    readonly onDidChange?: Event<void>;
    snapshot(): Promise<SourceServerDirectorySnapshot>;
    resolveProfileTarget(profileOrId: string | ConnectionProfile): Promise<Exclude<RemoteTarget, {
        kind: "server";
    }>>;
    resolveSourceLifecycleRoute(sourceServerId: string): Promise<SourceServerReconnectCandidate>;
    renameSource(sourceServerId: string, displayName: string): Promise<void>;
    renameProfile(profileId: string, displayName: string): Promise<void>;
    updateProfile(input: UpdateConnectionProfileInput): Promise<void>;
    setPreferredProfile(sourceServerId: string, profileId: string): Promise<void>;
    removeProfile(profileId: string): Promise<void>;
    removeSourceServer(sourceServerId: string): Promise<void>;
    recordConversationWorkspace?(sourceServerId: string, workspacePath: string): Promise<void>;
}
interface SourceServerManagementManager {
    listStates(): SourceServerConnectionStateSnapshot[];
    onDidAppendOperationLog: Event<SourceServerOperationLog>;
    getRecentOperationLogs(profile: Pick<ConnectionProfile, "profileId" | "sourceServerId">): SourceServerOperationLog[];
    onDidChangeState: Event<SourceServerConnectionStateSnapshot>;
    getOnlineConnection(sourceServerId: string): ManagedSourceServerConnection | undefined;
    connect(input: {
        profile: ConnectionProfile;
        target: Exclude<RemoteTarget, {
            kind: "server";
        }>;
        confirmIdentityChange?: boolean;
        membershipIntent?: "add" | "retain";
        context?: ConnectSourceServerOptions["context"];
    }): Promise<ManagedSourceServerConnection>;
    updateServer(input: {
        profile: ConnectionProfile;
        target: Exclude<RemoteTarget, {
            kind: "server";
        }>;
        force?: boolean;
        allowDowngrade?: boolean;
        resolveRelease?: SourceServerConnectionManagerOptions["resolveRelease"];
        context?: {
            onLog?: (event: {
                phase: string;
                message: string;
                progress?: number;
            }) => void;
        };
    }): Promise<ManagedSourceServerConnection>;
    cancelUpdate(profileId: string): boolean;
    stopSource(input: {
        sourceServerId: string;
        resolveOfflineRoute: () => Promise<SourceServerReconnectCandidate>;
    }): Promise<void>;
    restartSource(input: {
        sourceServerId: string;
        resolveOfflineRoute: () => Promise<SourceServerReconnectCandidate>;
    }): Promise<ManagedSourceServerConnection>;
    getSourceRunningTasks(input: {
        sourceServerId: string;
        resolveOfflineRoute: () => Promise<SourceServerReconnectCandidate>;
    }): Promise<SourceServerRunningTasksResult>;
    disconnect(sourceServerId: string): void;
    removeProfile(profileId: string): void;
}
export interface SourceServerManagementService extends ISourceServerManagementService {
    dispose(): void;
}
export declare function createSourceServerManagementService(options: {
    directory: SourceServerManagementDirectory;
    manager: SourceServerManagementManager;
    resolveRelease?: SourceServerConnectionManagerOptions["resolveRelease"];
    onDirectorySnapshot?: (snapshot: SourceServerDirectorySnapshot) => void;
    onBeforeSourceServerRemoved?: (sourceServerId: string) => Promise<void>;
    /** 归还未识别线路的本机成员预留；profiles 为操作完成后的线路集合。 */
    releaseUnboundProfileHost?: (profile: ConnectionProfile, profiles: readonly ConnectionProfile[]) => Promise<void>;
    onConnectionLog?: NonNullable<ConnectSourceServerOptions["context"]>["onLog"];
    now?: () => number;
}): SourceServerManagementService;
export {};
//# sourceMappingURL=sourceServerManagementService.d.ts.map