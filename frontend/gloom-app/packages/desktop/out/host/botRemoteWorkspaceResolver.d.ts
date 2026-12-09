import { type RemoteTarget } from "@gloom/shared";
import type { BotRemoteWorkspaceResolver } from "@gloom/services";
import type { SourceServerDirectory } from "./sourceServerDirectory.js";
import type { WindowRemoteLogicalSessionSnapshot } from "./windowRemoteConnectionRegistry.js";
/** Bot 与 Renderer 共用 Directory/Registry 的事实，旧回退快照不再决定 R3 路由。 */
export declare function resolveBotRemoteWorkspace(workspace: Parameters<BotRemoteWorkspaceResolver>[0], purpose: Parameters<BotRemoteWorkspaceResolver>[1], deps: {
    directory: Pick<SourceServerDirectory, "snapshot" | "resolveProfileTarget">;
    listSessions(): WindowRemoteLogicalSessionSnapshot[];
    getLegacyServerTarget?(identity: string): Promise<RemoteTarget | null>;
}): ReturnType<BotRemoteWorkspaceResolver>;
//# sourceMappingURL=botRemoteWorkspaceResolver.d.ts.map