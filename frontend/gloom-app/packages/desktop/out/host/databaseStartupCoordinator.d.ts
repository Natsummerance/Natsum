import { type DatabaseStartupState, type DatabaseMigrationFacts, type StartupDiskSummary } from "@gloom/shared";
type Report = (phase: DatabaseStartupState["phase"], databasePhase?: DatabaseStartupState["databasePhase"], details?: {
    databaseId: string;
    migration?: DatabaseMigrationFacts;
    finalDatabase?: boolean;
}) => void;
/** 每窗口一个启动所有者。失败只由显式 retry 推进，刷新和重复请求不重新执行 SQL。 */
export declare class DatabaseStartupCoordinator {
    private readonly options;
    private readonly baselines;
    private readonly migrations;
    private running;
    private started;
    private state;
    constructor(options: {
        startupId?: string;
        prepare: (report: Report) => Promise<void>;
        publish: (state: DatabaseStartupState) => void;
    });
    get snapshot(): DatabaseStartupState;
    publish(): void;
    updateDisk(disk: StartupDiskSummary[]): void;
    start(): Promise<void>;
    retry(attemptId: string): Promise<void>;
    private run;
}
export {};
//# sourceMappingURL=databaseStartupCoordinator.d.ts.map