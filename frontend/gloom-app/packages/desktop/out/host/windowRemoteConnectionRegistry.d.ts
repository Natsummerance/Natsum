import { type RemoteTarget, type SourceServerArtifactPolicy, type WorkspacePurpose, type WindowHostAttachmentScope, type WindowHostRemoteWorkspaceDescriptor } from "@gloom/shared";
export interface WindowRemoteAssetDirs {
    mockCdnDir?: string;
    remoteCdnBaseUrl?: string;
    remoteCdnBaseUrls?: string[];
    remoteCacheDir?: string;
    sourceServerArtifactPolicy?: SourceServerArtifactPolicy;
}
export interface WindowRemoteConnectionCloseEvent {
    exitCode: number | null;
    signal: string | null;
    error?: string;
    recoverable?: boolean;
    recoveryAttempt?: number;
    recoveryLimit?: number;
    recoveryBudgetExhausted?: boolean;
    reasonCode?: string;
    retryable?: boolean;
}
export interface WindowRemoteConnectionHandle<TServices, TCapabilities = never> {
    services: TServices;
    reusedConnectionTarget?: RemoteTarget;
    capabilities?: TCapabilities;
    dispose(): void | Promise<void>;
    onDidClose?(listener: (event: WindowRemoteConnectionCloseEvent) => void): {
        dispose(): void;
    };
    /** 同一 Source transport 自动重连完成；services/capabilities getter 已切到新连接。 */
    onDidReconnect?(listener: () => void): {
        dispose(): void;
    };
}
export interface WindowRemoteConnectionConnectRequest {
    membershipIntent?: "add" | "retain";
    existingSourceServerId?: string;
    target: RemoteTarget;
    remoteAssets: WindowRemoteAssetDirs;
    signal: AbortSignal;
    confirmSourceServerInstall?: boolean;
}
export type WindowRemoteConnectionState = "connecting" | "online" | "closing" | "failed" | "disconnected";
export interface WindowRemoteLogicalSessionSnapshot {
    sourceServerId?: string;
    remoteSessionId: string;
    requestId: string;
    target: RemoteTarget;
    workspacePath?: string;
    workspaceIdentity?: string;
    workspacePurpose?: WorkspacePurpose;
    generation: number;
    state: WindowRemoteConnectionState;
    sourceAvailability: "online" | "offline";
}
export declare class WindowRemoteConnectCancelledError extends Error {
    readonly code = "remote-connection-canceled";
    constructor();
}
export declare class WindowRemoteConnectionUnavailableError extends Error {
    constructor(remoteSessionId: string);
}
interface ConnectionEntry<TServices, TCapabilities> {
    key: string;
    sourceServerId?: string;
    target: RemoteTarget;
    state: WindowRemoteConnectionState;
    abortController: AbortController;
    sessions: Set<string>;
    ready: Promise<WindowRemoteConnectionHandle<TServices, TCapabilities>>;
    handle?: WindowRemoteConnectionHandle<TServices, TCapabilities>;
    closeSubscription?: {
        dispose(): void;
    };
    reconnectSubscription?: {
        dispose(): void;
    };
    reconnectFlight?: Promise<void>;
    replacementRetryTimer?: ReturnType<typeof setTimeout>;
    recoveryReplacements?: Array<{
        previous: LogicalSession<TServices, TCapabilities>;
        current: LogicalSession<TServices, TCapabilities>;
    }>;
    closePhase: "none" | "recovering" | "terminal";
    lastRecoveryAttemptNotified?: number;
    recoveryReady?: Promise<void>;
    recoveryFailure?: Error;
    resolveRecovery?: () => void;
    rejectRecovery?: (error: Error) => void;
    disposePromise?: Promise<void>;
    disposed: boolean;
    transitionEpoch: number;
    idleTimer?: ReturnType<typeof setTimeout>;
    idleReason: string;
    workspaceKeys: Set<string>;
    runningTaskCountByWorkspaceKey: Map<string, number>;
    workspaceRuntimeByKey: Map<string, WorkspaceRuntimeState>;
}
interface RemoteWorkspaceContext {
    workspacePath: string;
    workspaceIdentity?: string;
}
interface WorkspaceRuntimeState {
    context: RemoteWorkspaceContext;
    generation: number;
    pendingReleaseGeneration?: number;
    releaseInFlight?: Promise<void>;
}
interface LogicalSession<TServices, TCapabilities> {
    sourceServerId?: string;
    remoteSessionId: string;
    requestId: string;
    target: RemoteTarget;
    workspacePath?: string;
    workspaceIdentity?: string;
    workspacePurpose?: WorkspacePurpose;
    legacyWorkspaceIdentity?: string;
    generation: number;
    state: WindowRemoteConnectionState;
    sourceAvailability: "online" | "offline";
    entry: ConnectionEntry<TServices, TCapabilities>;
    workspaceKey?: string;
    workspaceGeneration?: number;
    workspaceReady: Promise<void>;
    workspaceReadyState: "pending" | "ready" | "failed";
    cancelled: boolean;
    rejectCancellation: (error: WindowRemoteConnectCancelledError) => void;
    cancellation: Promise<never>;
}
export declare function createWindowRemoteConnectionRegistry<TServices, TCapabilities = never>(options: {
    connect: (request: WindowRemoteConnectionConnectRequest) => Promise<WindowRemoteConnectionHandle<TServices, TCapabilities>>;
    createId: () => string;
    onConnectionChanged?: () => void;
    onSessionClosed?: (event: WindowRemoteConnectionCloseEvent & {
        remoteSessionId: string;
    }) => void;
    onSessionReconnected?: (event: {
        previous: WindowRemoteLogicalSessionSnapshot;
        current: WindowRemoteLogicalSessionSnapshot;
        services: TServices;
        isCurrent: () => boolean;
        commit: () => boolean;
    }) => void | Promise<void>;
    onSessionReconnectError?: (error: unknown) => void;
    releaseWorkspace?: (services: TServices, context: RemoteWorkspaceContext) => Promise<void>;
    onWorkspaceReleaseError?: (context: RemoteWorkspaceContext, error: unknown) => void;
    resolveSourceServerId?: (handle: WindowRemoteConnectionHandle<TServices, TCapabilities>) => string | undefined;
    shouldKeepConnectionAlive?: (handle: WindowRemoteConnectionHandle<TServices, TCapabilities>) => boolean;
    prepareWorkspaceIdentity?: (handle: WindowRemoteConnectionHandle<TServices, TCapabilities>, input: {
        sourceServerId: string;
        workspacePath: string;
        stableWorkspaceIdentity: string;
        legacyRouteHint?: string;
        signal?: AbortSignal;
    }) => Promise<void>;
    wslIdleTtlMs?: number;
    logicalReplacementRetryDelaysMs?: readonly number[];
}): {
    connectSource(params: {
        target: RemoteTarget;
        remoteAssets: WindowRemoteAssetDirs;
        membershipIntent?: "add" | "retain";
        existingSourceServerId?: string;
    }): Promise<{
        sourceServerId: string;
        handle: WindowRemoteConnectionHandle<TServices, TCapabilities>;
    }>;
    getOnlineSource: (sourceServerId: string) => WindowRemoteConnectionHandle<TServices, TCapabilities> | undefined;
    listConnections(): {
        sourceServerId: string | undefined;
        target: RemoteTarget;
        state: WindowRemoteConnectionState;
    }[];
    connect: (params: Parameters<(params: {
        requestId: string;
        target: RemoteTarget;
        remoteAssets: WindowRemoteAssetDirs;
        workspacePath?: string;
        workspaceIdentity?: string;
        workspacePurpose?: WorkspacePurpose;
        confirmSourceServerInstall?: boolean;
    }, admission?: {
        entry: ConnectionEntry<TServices, TCapabilities>;
        services: TServices;
        assertCurrent(): Promise<void>;
    }) => Promise<WindowHostRemoteWorkspaceDescriptor>>[0]) => Promise<{
        remoteSessionId: string;
        target: {
            kind: "ssh";
            host: string;
            username: string;
            port?: number | undefined;
            sshConfigAlias?: string | undefined;
            password?: string | undefined;
            privateKeyPath?: string | undefined;
            privateKeyPassphrase?: string | undefined;
            assetInstallMode?: "local-download-upload" | "remote-download" | undefined;
            resourcePackages?: {
                selectedPackageIds?: string[] | undefined;
            } | undefined;
        } | {
            kind: "wsl";
            distro?: string | undefined;
            user?: string | undefined;
        } | {
            kind: "docker";
            container: string;
        } | {
            kind: "server";
            url: string;
            name?: string | undefined;
            token?: string | undefined;
            workspacePath?: string | undefined;
            serverId?: string | undefined;
        };
        generation: number;
        reusedConnectionTarget?: {
            kind: "ssh";
            host: string;
            username: string;
            port?: number | undefined;
            sshConfigAlias?: string | undefined;
            password?: string | undefined;
            privateKeyPath?: string | undefined;
            privateKeyPassphrase?: string | undefined;
            assetInstallMode?: "local-download-upload" | "remote-download" | undefined;
            resourcePackages?: {
                selectedPackageIds?: string[] | undefined;
            } | undefined;
        } | {
            kind: "wsl";
            distro?: string | undefined;
            user?: string | undefined;
        } | {
            kind: "docker";
            container: string;
        } | {
            kind: "server";
            url: string;
            name?: string | undefined;
            token?: string | undefined;
            workspacePath?: string | undefined;
            serverId?: string | undefined;
        } | undefined;
        sourceServerId?: string | undefined;
        workspacePath?: string | undefined;
        workspaceIdentity?: string | undefined;
        workspacePurpose?: "project" | "conversation" | undefined;
    }>;
    openWorkspaceOnSource(params: {
        requestId: string;
        sourceServerId: string;
        workspacePath: string;
        workspaceIdentity?: string;
        workspacePurpose?: WorkspacePurpose;
        assertCurrent(): Promise<void>;
    }): Promise<WindowHostRemoteWorkspaceDescriptor>;
    cancelConnect: (requestId: string) => void;
    bindWorkspaceContext: (params: {
        remoteSessionId: string;
        workspacePath: string;
        workspaceIdentity: string;
        workspacePurpose?: WorkspacePurpose;
        legacyWorkspaceIdentity?: string;
        signal?: AbortSignal;
    }) => Promise<void>;
    resolveScopedServices: (scope: WindowHostAttachmentScope) => TServices;
    resolveScopedCapabilities: (scope: WindowHostAttachmentScope) => TCapabilities | undefined;
    getSession(remoteSessionId: string): WindowRemoteLogicalSessionSnapshot | null;
    listSessions(): WindowRemoteLogicalSessionSnapshot[];
    /**
     * 已就绪、未释放的连接（按连接去重，同一 SSH 连接上的多个 logical session 只出现一次）。
     * 供窗口级事实广播给每个远程 Host，例如动态工作流的用户选择（launch.md「The user's choice」）。
     */
    listReadyConnections(): Array<{
        target: RemoteTarget;
        services: TServices;
    }>;
    findSessionForWorkspace(params: {
        workspacePath: string;
        workspaceIdentity?: string;
    }): WindowRemoteLogicalSessionSnapshot | null;
    getStats(): {
        connectionCount: number;
        logicalSessionCount: number;
    };
    setWorkspaceRunningTaskCount(params: {
        workspacePath: string;
        workspaceIdentity?: string;
        runningTaskCount: number;
    }): void;
    waitForScopedServices(scope: WindowHostAttachmentScope): Promise<TServices>;
    disposeSession: (remoteSessionId: string) => Promise<void>;
    dispose(): Promise<void>;
};
export {};
//# sourceMappingURL=windowRemoteConnectionRegistry.d.ts.map