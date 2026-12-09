import type { SourceServerConnectionStateSnapshot } from "@gloom/shared";
import type { WindowRemoteConnectionCloseEvent } from "./windowRemoteConnectionRegistry.js";
export declare function isSourceServerAutomaticRecoveryTerminalState(state: SourceServerConnectionStateSnapshot | undefined): boolean;
export declare function createSourceServerRecoveryCloseEvent(state: SourceServerConnectionStateSnapshot): WindowRemoteConnectionCloseEvent | undefined;
//# sourceMappingURL=sourceServerRecoveryPolicy.d.ts.map