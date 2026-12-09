/**
 * host-database-startup 模块清单（architecture-governance managed 模块）。
 * 层：adapters。修改 requires 时同步更新 architecture-policy.yaml（检查器会校验两者一致）。
 */
export declare const hostDatabaseStartupModule: {
    readonly id: "host-database-startup";
    readonly requires: readonly ["project-storage", "shared", "desktop"];
    readonly provides: readonly ["host-database-startup"];
    readonly publicEntrypoints: readonly ["contract.ts", "tasksStorageWorker.ts", "hostDatabaseStartup.ts", "storagePreparationProcesses.ts"];
};
//# sourceMappingURL=module.d.ts.map