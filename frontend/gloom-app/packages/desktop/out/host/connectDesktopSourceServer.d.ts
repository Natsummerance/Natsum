import type { IBotsService, ServiceCollection } from "@gloom/services";
import type { DynamicWorkflowMode, WindowHostAttachmentScope } from "@gloom/shared";
import { connectServerRemoteOverDuplex, type ServerRemoteConnection, type ServerRemoteDuplexConnectionOptions } from "./serverRemoteConnection.js";
/** Desktop 私有回查与设置初始化跟随物理 Source 连接，每次重连重新建立。 */
export declare function connectDesktopSourceServer(options: ServerRemoteDuplexConnectionOptions, deps: {
    connectServer?: typeof connectServerRemoteOverDuplex;
    resolveServices(scope: WindowHostAttachmentScope): ServiceCollection;
    getBots(): IBotsService | undefined;
    readDynamicWorkflowMode(): Promise<DynamicWorkflowMode | undefined>;
    onModeSyncError(error: unknown): void;
}): Promise<ServerRemoteConnection>;
//# sourceMappingURL=connectDesktopSourceServer.d.ts.map