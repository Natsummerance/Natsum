import type { WindowHostAttachmentScope } from "@gloom/shared";
import type { GloomAgentV4ClientMode } from "@gloom/services";
export interface WindowHostAttachmentPort {
    once(event: "close", listener: () => void): unknown;
}
export interface WindowHostAttachmentHandle {
    dispose(): void;
}
export interface WindowHostResolvedAttachmentScope<TServices, TCapabilities = never> {
    services: TServices;
    generation: number;
    capabilities?: TCapabilities;
}
export interface WindowHostExposeAttachmentParams<TServices, TPort, TCapabilities = never> {
    requestId: string;
    attachmentId: string;
    clientMode: GloomAgentV4ClientMode;
    terminalOwnerId?: string;
    scope: WindowHostAttachmentScope;
    services: TServices;
    generation: number;
    capabilities?: TCapabilities;
    port: TPort;
}
export declare function createWindowHostAttachmentRegistry<TServices, TPort extends WindowHostAttachmentPort, TCapabilities = never>(options: {
    resolveScope: (scope: WindowHostAttachmentScope) => WindowHostResolvedAttachmentScope<TServices, TCapabilities>;
    expose: (params: WindowHostExposeAttachmentParams<TServices, TPort, TCapabilities>) => WindowHostAttachmentHandle;
}): {
    attach: (params: {
        requestId: string;
        attachmentId: string;
        clientMode: GloomAgentV4ClientMode;
        terminalOwnerId?: string;
        scope: WindowHostAttachmentScope;
        port: TPort;
    }) => void;
    detach: (attachmentId: string) => void;
    detachRemoteSessionAttachments: (remoteSessionId: string) => void;
    detachSourceSettingsAttachments: (sourceServerId: string) => void;
    detachStaleRemoteSessionAttachments: (remoteSessionId: string, currentGeneration: number) => void;
    size: () => number;
    list: () => {
        requestId: string;
        attachmentId: string;
        clientMode: GloomAgentV4ClientMode;
        scope: {
            kind: "local";
        } | {
            kind: "source-settings";
            sourceServerId: string;
        } | {
            kind: "remote";
            remoteSessionId: string;
            workspacePath: string;
            workspaceIdentity: string;
            sourceServerId?: string | undefined;
        };
        generation: number;
    }[];
    dispose(): void;
};
//# sourceMappingURL=windowHostAttachmentRegistry.d.ts.map