import { type IServerChannel } from "@gloom/rpc";
import type { IServiceAccessor } from "@gloom/services";
import { type ServerConnectOptions, type ServerRemoteInfo } from "@gloom/shared";
import { type ServerRemoteDuplexFactory } from "./serverRemoteDuplexTransport.js";
export interface ServerRemoteEndpoints {
    infoUrl: string;
    wsUrl: string;
    hostCapabilityUrl: string;
    hostWsUrl: string;
}
export interface ServerRemoteConnection {
    serverInfo: ServerRemoteInfo;
    services: IServiceAccessor;
    dispose(): void;
}
export interface ServerRemoteConnectionOptions {
    signal?: AbortSignal;
    commitMembership?(sourceServerId: string): Promise<void>;
    topicResourceChannel?: IServerChannel;
    fetchImpl?: typeof fetch;
    onClose?: (event: {
        code: number;
        reason: string;
    }) => void;
}
export interface ServerRemoteDuplexConnectionOptions {
    topicResourceChannel?: IServerChannel;
    ingressToken: string;
    createConnection: ServerRemoteDuplexFactory;
    onClose?: (event: {
        code: number;
        reason: string;
    }) => void;
}
export declare function resolveServerRemoteEndpoints(serverUrl: string): ServerRemoteEndpoints;
export declare function connectServerRemote(target: ServerConnectOptions, options?: ServerRemoteConnectionOptions): Promise<ServerRemoteConnection>;
export declare function connectServerRemoteOverDuplex(options: ServerRemoteDuplexConnectionOptions): Promise<ServerRemoteConnection>;
//# sourceMappingURL=serverRemoteConnection.d.ts.map