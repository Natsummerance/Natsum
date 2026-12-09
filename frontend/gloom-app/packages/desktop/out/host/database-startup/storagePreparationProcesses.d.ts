import { type DatabaseMigrationFacts, type DatabaseStartupState } from "@gloom/shared";
type Phase = NonNullable<DatabaseStartupState["databasePhase"]>;
export declare function prepareHostStorage(path: string, report: (phase: Phase, migration?: DatabaseMigrationFacts) => void, signal: AbortSignal): Promise<void>;
/** 在 Host 所属 Worker 运行同一 CLI bundle 的存储入口；Host 退出不会留下持锁孤儿进程。 */
export declare function prepareSessionStorage(options: {
    cwd: string;
    env?: Record<string, string>;
    signal: AbortSignal;
    report: (phase: Phase, details?: {
        databaseId: string;
        migration?: DatabaseMigrationFacts;
    }) => void;
    preparedPaths?: Set<string>;
    observePath: (path: string) => Promise<void>;
}): Promise<void>;
export {};
//# sourceMappingURL=storagePreparationProcesses.d.ts.map