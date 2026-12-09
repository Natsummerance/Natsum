import { z } from "zod";
export declare const tasksStorageWorkerDataSchema: z.ZodObject<{
    path: z.ZodString;
}, z.core.$strict>;
export declare const workerMessageSchema: z.ZodDiscriminatedUnion<[z.ZodObject<{
    type: z.ZodLiteral<"progress">;
    migration: z.ZodOptional<z.ZodObject<{
        kind: z.ZodEnum<{
            none: "none";
            initialize: "initialize";
            upgrade: "upgrade";
        }>;
        executedCount: z.ZodNumber;
        committedCount: z.ZodNumber;
        lastAppliedMigrationId: z.ZodOptional<z.ZodNullable<z.ZodString>>;
    }, z.core.$strict>>;
    phase: z.ZodEnum<{
        ready: "ready";
        checking: "checking";
        waiting_for_lock: "waiting_for_lock";
        migrating: "migrating";
        committing: "committing";
        maintaining: "maintaining";
    }>;
}, z.core.$strict>, z.ZodObject<{
    type: z.ZodLiteral<"done">;
}, z.core.$strict>, z.ZodObject<{
    sqliteCode: z.ZodOptional<z.ZodNumber>;
    systemCode: z.ZodOptional<z.ZodString>;
    migrationId: z.ZodOptional<z.ZodString>;
    type: z.ZodLiteral<"failed">;
    errorCode: z.ZodEnum<{
        permission_denied: "permission_denied";
        storage_full: "storage_full";
        io_error: "io_error";
        out_of_memory: "out_of_memory";
        corrupt: "corrupt";
        open_failed: "open_failed";
        lock_timeout: "lock_timeout";
        checksum_mismatch: "checksum_mismatch";
        sql_failed: "sql_failed";
        startup_status_timeout: "startup_status_timeout";
        transport_closed: "transport_closed";
        unsupported_runtime: "unsupported_runtime";
    }>;
    migration: z.ZodOptional<z.ZodObject<{
        kind: z.ZodEnum<{
            none: "none";
            initialize: "initialize";
            upgrade: "upgrade";
        }>;
        executedCount: z.ZodNumber;
        committedCount: z.ZodNumber;
        lastAppliedMigrationId: z.ZodOptional<z.ZodNullable<z.ZodString>>;
    }, z.core.$strict>>;
}, z.core.$strict>], "type">;
export type TasksStorageWorkerMessage = z.infer<typeof workerMessageSchema>;
//# sourceMappingURL=contract.d.ts.map