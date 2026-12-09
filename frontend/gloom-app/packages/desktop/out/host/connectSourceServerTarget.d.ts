import type { RemoteTarget } from "@gloom/shared";
import type { SourceServerDirectory } from "./sourceServerDirectory.js";
import { type ConnectSourceServerOptions, type SourceServerConnectionManager } from "./sourceServerConnectionManager.js";
/** Host 手动连接入口：目录持有 profile/凭据，Manager 决定实际连接归属。 */
export declare function connectSourceServerTarget(directory: Pick<SourceServerDirectory, "ensureProfile">, manager: Pick<SourceServerConnectionManager, "connect">, options: Omit<ConnectSourceServerOptions, "profile" | "target"> & {
    target: Exclude<RemoteTarget, {
        kind: "server";
    }>;
}): Promise<{
    profile: {
        transport: "ssh";
        target: {
            kind: "ssh";
            host: string;
            username: string;
            port?: number | undefined;
            sshConfigAlias?: string | undefined;
            privateKeyPath?: string | undefined;
            assetInstallMode?: "local-download-upload" | "remote-download" | undefined;
            resourcePackages?: {
                selectedPackageIds?: string[] | undefined;
            } | undefined;
            passwordCredentialKey?: string | undefined;
            privateKeyPassphraseCredentialKey?: string | undefined;
        };
        profileId: string;
        createdAt: number;
        lifecycleState: "active" | "retired";
        sourceServerId?: string | undefined;
        displayName?: string | undefined;
        lastConnectedAt?: number | undefined;
        lastConnectError?: string | undefined;
        retiredReason?: "source-reinstalled" | undefined;
        retiredAt?: number | undefined;
    } | {
        transport: "wsl";
        target: {
            kind: "wsl";
            distro?: string | undefined;
            user?: string | undefined;
        };
        profileId: string;
        createdAt: number;
        lifecycleState: "active" | "retired";
        sourceServerId?: string | undefined;
        displayName?: string | undefined;
        lastConnectedAt?: number | undefined;
        lastConnectError?: string | undefined;
        retiredReason?: "source-reinstalled" | undefined;
        retiredAt?: number | undefined;
    } | {
        transport: "docker";
        target: {
            kind: "docker";
            container: string;
        };
        profileId: string;
        createdAt: number;
        lifecycleState: "active" | "retired";
        sourceServerId?: string | undefined;
        displayName?: string | undefined;
        lastConnectedAt?: number | undefined;
        lastConnectError?: string | undefined;
        retiredReason?: "source-reinstalled" | undefined;
        retiredAt?: number | undefined;
    };
    connection: import("./sourceServerConnectionManager.js").ManagedSourceServerConnection;
}>;
//# sourceMappingURL=connectSourceServerTarget.d.ts.map