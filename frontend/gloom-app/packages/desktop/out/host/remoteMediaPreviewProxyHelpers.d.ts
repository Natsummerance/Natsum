import type { IncomingMessage, Server, ServerResponse } from "node:http";
export type DrainWaitResult = "drain" | "closed";
export declare function waitForDrainOrDisconnect(request: IncomingMessage, response: ServerResponse): Promise<DrainWaitResult>;
export declare function isPathWithinWorkspace(path: string, workspacePath: string): boolean;
export declare function parseRange(value: string | undefined, size: number): {
    start: number;
    end: number;
} | undefined | "invalid";
export declare function writeError(response: ServerResponse, message: string, statusCode: number): void;
export declare function listen(server: Server): Promise<void>;
//# sourceMappingURL=remoteMediaPreviewProxyHelpers.d.ts.map