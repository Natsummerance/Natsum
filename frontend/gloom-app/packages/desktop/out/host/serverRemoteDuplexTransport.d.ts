import { Agent } from "node:http";
import type { Duplex } from "node:stream";
import { WebSocket } from "ws";
export type ServerRemoteDuplexFactory = () => Duplex | Promise<Duplex>;
export declare function createReusableDuplexHttpAgent(createConnection: ServerRemoteDuplexFactory): Promise<Agent>;
export interface DuplexJsonRequestOptions {
    url: string;
    method?: "GET" | "POST";
    headers?: Record<string, string>;
    body?: string | Uint8Array;
    createConnection: ServerRemoteDuplexFactory;
    agent?: Agent;
}
export declare function requestJsonOverDuplex<T>(options: DuplexJsonRequestOptions): Promise<{
    status: number;
    body: T;
}>;
export interface DuplexWebSocketOptions {
    url: string;
    headers?: Record<string, string>;
    createConnection: ServerRemoteDuplexFactory;
    agent?: Agent;
    onSocketCreated?: (socket: WebSocket) => void;
}
export declare function connectWebSocketOverDuplex(options: DuplexWebSocketOptions): Promise<WebSocket>;
//# sourceMappingURL=serverRemoteDuplexTransport.d.ts.map