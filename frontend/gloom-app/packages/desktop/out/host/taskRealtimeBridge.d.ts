import type { SessionRealtimePort } from "@gloom/services";
import { type TaskRealtimeHostDeliveryKind } from "@gloom/shared";
interface ParentPortLike {
    postMessage(message: unknown): void;
    on(event: "message", listener: (event: {
        data: unknown;
    }) => void): void;
    off(event: "message", listener: (event: {
        data: unknown;
    }) => void): void;
}
interface HostInitLike {
    type: string;
    hostId?: string;
    deliveryKind?: TaskRealtimeHostDeliveryKind;
}
export declare function createTaskRealtimeBridgeForHostInit(message: HostInitLike, parentPort: ParentPortLike): SessionRealtimePort | null;
export declare function createTaskRealtimeBridge(params: {
    hostId: string;
    deliveryKind?: TaskRealtimeHostDeliveryKind;
    parentPort: ParentPortLike;
    seenEventLimit?: number;
}): SessionRealtimePort;
export {};
//# sourceMappingURL=taskRealtimeBridge.d.ts.map