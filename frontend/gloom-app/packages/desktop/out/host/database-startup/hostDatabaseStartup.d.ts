import type { DatabaseStartupState } from "@gloom/shared";
import { DatabaseStartupCoordinator } from "../databaseStartupCoordinator.js";
export declare function createHostDatabaseStartup(options: {
    startupId?: string;
    cwd: string;
    workingDirectories?: string[];
    env?: Record<string, string>;
    publish: (state: DatabaseStartupState) => void;
    initializeServices: () => Promise<void>;
    onFailure: (error: unknown) => void;
}): {
    coordinator: DatabaseStartupCoordinator;
    dispose: () => void;
};
//# sourceMappingURL=hostDatabaseStartup.d.ts.map