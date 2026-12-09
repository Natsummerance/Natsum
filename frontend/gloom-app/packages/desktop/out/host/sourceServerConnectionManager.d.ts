import { type SourceServerRunningTasksResult } from "@gloom/shared";
import { type Event } from "@gloom/rpc";
import type { ConnectionProfile, RemoteTarget, ServerRemoteInfo, CompatibilityManifest, SourceServerArtifactPolicy, SourceServerConnectionStateSnapshot } from "@gloom/shared";
import type { IServiceAccessor } from "@gloom/services";
import { type ServerReleaseAsset, type SourceServerFileTransfer, type SourceServerTransportAdapter, type TransportContext } from "@gloom/server/source-server";
import { type ServerRemoteConnection, type ServerRemoteDuplexConnectionOptions } from "./serverRemoteConnection.js";
import type { SourceServerDirectory } from "./sourceServerDirectory.js";
export type { SourceServerConnectionState, SourceServerConnectionStateSnapshot, } from "@gloom/shared";
export interface ManagedSourceServerConnection {
    /** 本次调用复用物理连接时的实际脱敏目标；不写入在线 owner。 */
    reusedConnectionTarget?: RemoteTarget;
    sourceServerId: string;
    profileId: string;
    serverInfo: ServerRemoteInfo;
    services: IServiceAccessor;
}
/** 会让远端主动断线的设备级生命周期操作。 */
type LifecycleOperationKind = "update" | "stop" | "restart";
/**
 * 让同 Source 在线连接关闭成为“预期断线”的生命周期操作：更新与重启，完成后由 reconnect 换代。
 * 停止在执行远端命令前已删除恢复意图并释放连接，不属于此类。
 */
type ExpectedDisconnectOperationKind = Exclude<LifecycleOperationKind, "stop">;
export type SourceServerConnectionInvalidatedEvent = {
    sourceServerId: string;
    /** 更新或重启远端服务让在线连接失效；两者都可恢复，完成后由 reconnect 换代。 */
    reason: ExpectedDisconnectOperationKind;
} | {
    sourceServerId: string;
    reason: "profile-removed";
    recoverable: false;
};
export declare class SourceServerInstallRequiredError extends Error {
    readonly profileId: string;
    readonly code: "source-server-install-required";
    readonly retryable = false;
    constructor(profileId: string);
}
export declare class SourceServerUpgradeRequiredError extends Error {
    readonly profileId: string;
    readonly upgradeTarget: "controller" | "server";
    readonly currentVersion: string;
    readonly minimumVersion: string;
    readonly reason: "compatibility" | "development-archive";
    readonly code: "source-server-upgrade-required";
    readonly retryable = false;
    constructor(profileId: string, upgradeTarget: "controller" | "server", currentVersion: string, minimumVersion: string, reason?: "compatibility" | "development-archive");
}
export declare class SourceServerIdentityChangePendingError extends Error {
    readonly profileId: string;
    readonly pendingSourceServerId: string;
    readonly code: "source-server-identity-change-pending";
    readonly retryable = false;
    constructor(profileId: string, pendingSourceServerId: string);
}
export interface SourceServerConnectionManagerOptions {
    /** 成员关系归持久化端口；连接管理器只负责 admission 和握手提交的时序。 */
    admitConnection?: (input: {
        profile: ConnectionProfile;
        intent: "add" | "retain";
        confirmIdentityChange: boolean;
    }) => Promise<(sourceServerId: string) => Promise<void>>;
    directory: {
        recordLastOnline?(sourceServerId: string, timestamp: number): Promise<void>;
        markSourceUninstalled?(profileId: string): Promise<void>;
        recordHandshake(profileId: string, handshake: Parameters<SourceServerDirectory["recordHandshake"]>[1], options?: Parameters<SourceServerDirectory["recordHandshake"]>[2]): Promise<{
            identityChanged: boolean;
            effectiveProfile?: ConnectionProfile;
        }>;
    };
    createAdapter?: (kind: "ssh" | "wsl" | "docker") => SourceServerTransportAdapter;
    connectServer?: (options: ServerRemoteDuplexConnectionOptions) => Promise<ServerRemoteConnection>;
    now?: () => number;
    logWarn?: (message: string, error: Error) => void;
    onProjectChange?: (sourceServerId: string) => void;
    compatibilityManifest?: CompatibilityManifest;
    sourceServerArtifactPolicy?: SourceServerArtifactPolicy;
    resolveRelease?: (probe: Awaited<ReturnType<SourceServerTransportAdapter["probe"]>>, target: Exclude<RemoteTarget, {
        kind: "server";
    }>, options?: {
        metadataOnly?: boolean;
    } & Pick<TransportContext, "signal" | "onLog">) => Promise<ServerReleaseAsset>;
}
export interface ConnectSourceServerOptions {
    membershipIntent?: "add" | "retain";
    profile: ConnectionProfile;
    target: RemoteTarget;
    release?: ServerReleaseAsset;
    allowInstall?: boolean;
    confirmIdentityChange?: boolean;
    resolveRelease?: SourceServerConnectionManagerOptions["resolveRelease"];
    context?: TransportContext;
    onDiagnosticPhase?: (phase: string) => void;
    /** 仅实际执行探测/握手的 flight 在升级等待点调用，join 请求不得提交另一份凭据。 */
    onAuthenticatedUpgradeRequired?: () => Promise<void>;
}
export interface StartupReconnectResult {
    profileId: string;
    status: "online" | "failed";
    error?: string;
}
interface ReconnectInput {
    profile: ConnectionProfile;
    target: Exclude<RemoteTarget, {
        kind: "server";
    }>;
    context: TransportContext;
}
/** 设备级操作（停止、重启、读取运行中任务）执行远端命令所用的连接与凭据。 */
type SourceOperationRoute = Pick<ReconnectInput, "profile" | "target">;
export declare class SourceServerConnectionManager {
    private readonly options;
    private readonly adapters;
    private readonly states;
    private readonly compatibilityByProfileId;
    private readonly onlineBySourceServerId;
    private readonly connectFlights;
    private readonly stateEmitter;
    private readonly reconnectEmitter;
    private readonly connectionInvalidatedEmitter;
    private readonly reconnectInputs;
    private readonly profileIdsBySourceServerId;
    private readonly retryTimers;
    private readonly offlineProbeTimers;
    private readonly lifecycleOperationFlights;
    readonly onDidChangeState: Event<SourceServerConnectionStateSnapshot>;
    readonly onDidReconnect: Event<ManagedSourceServerConnection>;
    readonly onDidInvalidateConnection: Event<SourceServerConnectionInvalidatedEvent>;
    private readonly createAdapter;
    private readonly connectServer;
    private readonly now;
    private readonly compatibilityManifest;
    private readonly operationLogs;
    readonly onDidAppendOperationLog: any;
    getRecentOperationLogs(profile: Pick<ConnectionProfile, "profileId" | "sourceServerId">): {
        profileId: string;
        operation: "connect" | "restart" | "update" | "stop";
        phase: string;
        level: "error" | "info" | "warn";
        message: string;
        timestamp: number;
        progress?: number | undefined;
    }[];
    constructor(options: SourceServerConnectionManagerOptions);
    connect(options: ConnectSourceServerOptions): Promise<ManagedSourceServerConnection>;
    private reusedConnection;
    private connectForSource;
    getStateByProfile(profileId: string): SourceServerConnectionStateSnapshot;
    listStates(): SourceServerConnectionStateSnapshot[];
    reconnectOnStartup(candidates: Array<{
        profile: ConnectionProfile;
        target: Exclude<RemoteTarget, {
            kind: "server";
        }>;
    }>, options?: {
        maxConcurrency?: number;
        timeoutMs?: number;
    }): Promise<StartupReconnectResult[]>;
    getOnlineConnection(sourceServerId: string): ManagedSourceServerConnection | undefined;
    getFileTransfer(sourceServerId: string): SourceServerFileTransfer;
    updateServer(options: {
        profile: ConnectionProfile;
        target: Exclude<RemoteTarget, {
            kind: "server";
        }>;
        force?: boolean;
        allowDowngrade?: boolean;
        context?: TransportContext;
        release?: ServerReleaseAsset;
        resolveRelease?: SourceServerConnectionManagerOptions["resolveRelease"];
    }): Promise<ManagedSourceServerConnection>;
    /**
     * 取消该线路处于本机阶段（probe、release 解析与本机下载）的更新（R3 §6.3），返回是否取消了更新。
     * 远端阶段或没有更新时为空操作并返回 false。取消不是断开：不删除恢复意图，由 updateServerOnce
     * 按失败路径收口且不写错误字段。
     */
    cancelUpdate(profileId: string): boolean;
    private updateServerOnce;
    /**
     * 经 transport 执行只读的 `running-tasks --json`。清单走控制命令，不扩展持久化 status 格式；
     * 远端输出 null（Core 尚未上报）、命令失败或输出不符 schema 都返回 undefined，即“清单不可用”。
     */
    private readRunningTasks;
    /**
     * 停止 / 重启确认前按设备读取运行中任务（RDLC-01，R3 §8.4.5）。路由与凭据规则同停止和重启：
     * 有恢复意图时沿用其连接与内存中的凭据，否则由调用方解析可静默取得凭据的离线路由
     * （取不到时抛 `credentials-required`）。只读：不登记生命周期操作，不改变连接状态，也不写设备
     * 操作日志（日志按设备只保留最近一次操作，读取不能覆盖它）。
     */
    getSourceRunningTasks(input: {
        sourceServerId: string;
        resolveOfflineRoute: () => Promise<SourceOperationRoute>;
    }): Promise<SourceServerRunningTasksResult>;
    /**
     * 设备级操作（停止、重启、读取运行中任务）的唯一路由解析：Source 有恢复意图（在线、重试或离线探测中）
     * 时沿用其连接与内存中的凭据；否则由调用方按默认连接、最近连接解析可静默取得凭据的离线路由。
     * 读取凭据会让出执行权，期间手动连接可能已发布恢复意图：恢复意图的连接优先，保证操作的 Profile
     * 就是之后承接恢复的那条连接。让出执行权后的互斥复查由调用方负责。
     */
    private resolveSourceOperationRoute;
    /**
     * 更新与重启失败的统一收口（R3 §8.4.5）。物理连接已不在时：有恢复意图且非终态从第一档自动恢复；
     * 没有恢复意图时，更新保持 offline 带错误，重启显示连接失败（`failed`）。连接仍在时恢复操作前状态。
     */
    private settleFailedLifecycleOperation;
    /**
     * 重启设备上的远端服务（RDLC-01，R3 §8.4.5）。登记 `restart` 生命周期操作 flight 并清恢复定时器，
     * 设备显示“连接中”；经 transport 执行 `restart --json`，远端旧进程退出引起的在线连接关闭视为预期断线。
     * 远端确认新 daemon ready 后走现有连接流程并发出 reconnect，由 Registry 为已打开的 workspace 换代。
     *
     * 路由同停止：Source 有恢复意图时沿用其连接与内存中的凭据；否则由调用方按默认连接、最近连接
     * 解析可静默取得凭据的连接。
     */
    restartSource(input: {
        sourceServerId: string;
        resolveOfflineRoute: () => Promise<SourceOperationRoute>;
    }): Promise<ManagedSourceServerConnection>;
    /**
     * 停止设备上的远端服务（RDLC-01，R3 §8.4.5）。先完整执行显式断开收口（清定时器、中止在途连接、
     * 删除恢复意图、释放连接、置 offline），再经 transport 执行 `stop --wait --json`。恢复意图已删除，
     * 远端退出引起的连接关闭不会排重试或离线探测；成功和失败都保持 offline。
     *
     * 路由：Source 仍有恢复意图（在线、重试或离线探测中）时沿用其连接与内存中的凭据；
     * 否则由调用方按默认连接、最近连接解析可静默取得凭据的连接。
     */
    stopSource(input: {
        sourceServerId: string;
        resolveOfflineRoute: () => Promise<SourceOperationRoute>;
    }): Promise<void>;
    disconnect(sourceServerId: string): void;
    removeProfile(profileId: string): void;
    /**
     * 显式断开收口。返回被删除的恢复意图 target：它的 transport 会话由调用方释放（停止要先用它执行远端命令）。
     */
    private disconnectSource;
    dispose(): void;
    private connectOnce;
    private getAdapter;
    /**
     * 释放 target 的 transport 会话（SSH 连接、WSL 子进程等，含其中的凭据）。恢复意图仍持有同一 target 时保留，
     * 供重试、离线探测和设备操作复用。
     *
     * Bug 原因：Adapter 按 target 对象缓存会话，只在连接中止或 Host 释放时关闭；显式断开、停止、恢复意图换 target
     * 以及一次性操作结束后都没有释放，停止远端服务后本机仍连着设备。target 的持有者结束时统一经这里释放。
     */
    private releaseTargetTransport;
    private handleUnexpectedClose;
    /**
     * 让在线连接关闭成为“预期断线”的操作（更新或重启；按互斥矩阵二者不会并存）。停止在执行远端命令前
     * 已删除恢复意图并释放连接，其间用户另行建立的新连接按普通断线恢复，不能被当成换代吞掉。
     */
    private expectedDisconnectOperation;
    /**
     * 同 Source 互斥：停止、重启与任何操作互斥；多个更新经 sibling Profile 并存保持现状。
     * 同一 Profile 只允许一个更新，由 updateServer 按 profileId 另行检查（尚无 sourceServerId 的线路也适用）。
     */
    private assertLifecycleOperationCanStart;
    /**
     * 登记生命周期操作 flight 的唯一入口。调用方须先完成互斥检查（让出执行权后要复查），并在写操作
     * 日志前登记；flight 由同一调用方在操作日志结束后摘除。
     */
    private registerLifecycleOperation;
    private invalidateOnlineConnectionForLifecycleOperation;
    private scheduleOnlineRetry;
    private enterOfflineProbe;
    private stopAutomaticRecoveryForTerminalFailure;
    private profileIdsForSource;
    private rememberSourceProfiles;
    private clearRecoveryTimers;
    private setState;
}
//# sourceMappingURL=sourceServerConnectionManager.d.ts.map