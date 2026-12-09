import { type Event } from "@gloom/rpc";
import { type ConnectionProfile, type SourceServerRecord, type SourceServerWorkspaceHistoryEntry, type RemoteTarget, type SourceServerDeclaredWorkspaceWire } from "@gloom/shared";
import type { ICredentialService, ISettingService, UpdateConnectionProfileInput } from "@gloom/services";
import { type ControllerRemoteIdentityMigrationReport } from "@gloom/services/node";
export interface SourceServerDirectoryOptions {
    settingService: ISettingService;
    credentialService: ICredentialService;
    createProfileId?: () => string;
    now?: () => number;
    migrateControllerIdentity?: (input: {
        oldWorkspaceKey: string;
        newWorkspaceKey: string;
    }) => Promise<ControllerRemoteIdentityMigrationReport>;
    /** 远端 identity 被 canonical 覆盖等非错误诊断信息；生产环境应注入 no-op。 */
    logDebug?: (message: string) => void;
    /** 可恢复的降级（如凭据无法解密被跳过）；生产环境保留。 */
    logWarn?: (message: string) => void;
}
export interface SourceServerHandshakeRecord {
    sourceServerId: string;
    osUser?: string;
    hostname?: string;
    version: string;
    connectedAt?: number;
    workspaces?: readonly SourceServerDeclaredWorkspaceWire[];
}
export interface SourceServerHandshakeResult {
    identityChanged: boolean;
    migrationFailures: string[];
    effectiveProfileId: string;
    effectiveProfile: ConnectionProfile;
}
export interface SourceServerDirectorySnapshot {
    profiles: ConnectionProfile[];
    servers: SourceServerRecord[];
    workspaceHistory: SourceServerWorkspaceHistoryEntry[];
}
export interface SourceServerReconnectCandidate {
    profile: ConnectionProfile;
    target: Exclude<RemoteTarget, {
        kind: "server";
    }>;
}
export declare class SourceServerDirectory {
    private readonly options;
    private readonly createProfileId;
    private readonly now;
    private initializePromise;
    private writeChain;
    private readonly changeEmitter;
    /** 当前 enqueue 操作内是否发生过成功的持久化写入；enqueue 串行执行，实例字段无并发窗口。 */
    private didPersistInCurrentOperation;
    private readonly migrateControllerIdentity;
    constructor(options: SourceServerDirectoryOptions);
    /** 目录持久化成功后的统一变更通知，管理服务负责将其映射为 generation。 */
    readonly onDidChange: Event<void>;
    initialize(): Promise<void>;
    snapshot(): Promise<SourceServerDirectorySnapshot>;
    resolveLegacyWorkspaceIdentity(input: {
        profileId: string;
        workspacePath: string;
        fallback: string;
    }): Promise<string>;
    ensureProfile(target: Exclude<RemoteTarget, {
        kind: "server";
    }>, options?: {
        deferCredentials?: boolean;
    }): Promise<ConnectionProfile>;
    listStartupReconnectCandidates(): Promise<SourceServerReconnectCandidate[]>;
    /**
     * 设备级生命周期操作（停止远端服务等）在设备离线时的路由：与启动静默重连候选同一排序，
     * 默认连接优先、再按最近连接时间，取第一条能静默取得凭据的连接；都取不到时返回
     * `credentials-required`。在线连接由连接管理器优先使用，不经过这里。
     */
    resolveSourceLifecycleRoute(sourceServerId: string): Promise<SourceServerReconnectCandidate>;
    private resolveSilentSourceRoute;
    recordLastOnline(sourceServerId: string, timestamp: number): Promise<void>;
    recordHandshake(profileId: string, handshake: SourceServerHandshakeRecord, options?: {
        confirmIdentityChange?: boolean;
    }): Promise<SourceServerHandshakeResult>;
    recordWorkspaceOpen(input: {
        profileId: string;
        sourceServerId: string;
        workspacePath: string;
        workspaceIdentity: string;
        workspacePurpose?: "project" | "conversation";
        legacyWorkspaceIdentity?: string;
        openedAt?: number;
        signal?: AbortSignal;
    }): Promise<void>;
    recordConversationWorkspace(sourceServerId: string, workspacePath: string): Promise<void>;
    renameSource(sourceServerId: string, displayName: string): Promise<void>;
    renameProfile(profileId: string, displayName: string): Promise<void>;
    updateProfile(input: UpdateConnectionProfileInput): Promise<void>;
    setPreferredProfile(sourceServerId: string, profileId: string): Promise<void>;
    resolveProfileTarget(profileOrId: string | ConnectionProfile): Promise<Exclude<RemoteTarget, {
        kind: "server";
    }>>;
    removeProfile(profileId: string): Promise<void>;
    removeSourceServer(sourceServerId: string): Promise<void>;
    markSourceUninstalled(profileId: string): Promise<void>;
    private commitIdentityReplacement;
    private migrateLegacyRemoteEntries;
    private persistLegacyRemoteEntries;
    private repairDanglingProfileCredentials;
    private migrateProfileTarget;
    private profileTargetFromRemote;
    /** Directory 内全部凭据读取的唯一入口：本机无法解密的记录视为“无可用值”。 */
    private loadUsableCredential;
    private copyFirstAvailableCredential;
    private persistProfileCredentials;
    private restoreCredentials;
    private resolveSilentTarget;
    private enqueue;
    /** 目录持久化写入的唯一入口：写入成功即标记本次 enqueue 操作需要发布变更事件。 */
    private persistSettings;
}
//# sourceMappingURL=sourceServerDirectory.d.ts.map