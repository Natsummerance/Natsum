import type { GloomTaskMeta } from "@gloom/shared";
import type { GloomArchivedTaskDeletionResult } from "@gloom/services";
import { type ControllerSubscribeResult, type WindowHostControllerTaskFrame, type WindowHostControllerTaskRow, type WindowHostControllerTopic, type WindowHostControllerWorkspaceFact, type WindowHostControllerWorkspaceFrame, type WindowHostTaskAddress } from "@gloom/shared/gloom-protocol-v4";
export type WindowHostControllerSourceScope = {
    kind: "local";
    workspacePath: string;
    workspaceIdentity?: string;
} | {
    kind: "remote";
    sourceServerId?: string;
    serverDisplayName?: string;
    remoteSessionId?: string;
    workspacePath: string;
    workspaceIdentity: string;
};
export interface WindowHostControllerTaskMembership {
    meta: GloomTaskMeta;
    membership: {
        pinned: boolean;
        archived: boolean;
        active: boolean;
    };
    searchSnippets?: string[];
}
export interface WindowHostControllerSessionOverlay {
    taskId: string;
    liveStatus: WindowHostControllerTaskRow["liveStatus"];
    title?: string;
    titleSource?: "default" | "generated" | "custom";
    updatedAt?: number;
    pendingInteraction?: GloomTaskMeta["pendingInteraction"];
    activity?: NonNullable<WindowHostControllerTaskRow["activity"]>;
}
export type WindowHostControllerMutation = {
    kind: "rename";
    title: string;
} | {
    kind: "pin";
    pinned: boolean;
} | {
    kind: "archive";
    archived: boolean;
} | {
    kind: "delete";
} | {
    kind: "delete-archived";
} | {
    kind: "delete-archived-batch";
    taskIds: string[];
} | {
    kind: "mark-read";
    expectedUnreadAt?: number;
} | {
    kind: "mark-unread";
} | {
    kind: "open";
} | {
    kind: "resume";
};
export type WindowHostControllerMutationResult = void | boolean | GloomArchivedTaskDeletionResult | GloomTaskMeta;
interface ControllerSource {
    scope: WindowHostControllerSourceScope;
    sourceAvailability: "online" | "offline";
    connectionState: WindowHostControllerWorkspaceFact["connectionState"];
    memberships: Map<string, WindowHostControllerTaskMembership>;
    overlays: Map<string, WindowHostControllerSessionOverlay>;
    rows: Map<string, WindowHostControllerTaskRow>;
    mutate: (address: WindowHostTaskAddress, mutation: WindowHostControllerMutation) => Promise<WindowHostControllerMutationResult> | WindowHostControllerMutationResult;
}
interface ControllerSubscriber {
    topic: WindowHostControllerTopic;
    subscriptionId: string;
    onFrame: (frame: WindowHostControllerTaskFrame | WindowHostControllerWorkspaceFrame) => void;
}
export declare function createWindowHostControllerProjection(options: {
    createId: () => string;
}): {
    registerSource(params: {
        scope: WindowHostControllerSourceScope;
        mutate: ControllerSource["mutate"];
    }): void;
    replaceSourceSnapshot(params: {
        scope: WindowHostControllerSourceScope;
        taskIndex: WindowHostControllerTaskMembership[];
        sessionsIndex: WindowHostControllerSessionOverlay[];
        replacesScope?: WindowHostControllerSourceScope;
    }): void;
    replaceSourceSessionOverlays(scope: WindowHostControllerSourceScope, sessionsIndex: WindowHostControllerSessionOverlay[]): void;
    disconnectSource(scope: WindowHostControllerSourceScope): void;
    removeSource(scope: WindowHostControllerSourceScope): void;
    discardSource(scope: WindowHostControllerSourceScope): void;
    getTasks: () => WindowHostControllerTaskRow[];
    mutate(address: WindowHostTaskAddress, mutation: WindowHostControllerMutation): Promise<WindowHostControllerMutationResult>;
    subscribe(params: {
        topic: WindowHostControllerTopic;
        onFrame: ControllerSubscriber["onFrame"];
    }): ControllerSubscribeResult["ack"] & {
        ack: ControllerSubscribeResult["ack"];
        dispose(): void;
    };
    resync(subscriptionId: string): ControllerSubscribeResult["ack"];
};
export {};
//# sourceMappingURL=windowHostControllerProjection.d.ts.map