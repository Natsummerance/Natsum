import { type SourceServerManagementSnapshot } from "@gloom/shared";
import type { ManagedSourceServerConnection } from "./sourceServerConnectionManager.js";
import type { SourceServerDirectorySnapshot } from "./sourceServerDirectory.js";
/** Host 管理服务持有的统计投影；远端读取不阻塞本机目录，连接换代后旧结果失效。 */
export declare function createSourceServerMigrationCounts(options: {
    getOnlineConnection(sourceServerId: string): ManagedSourceServerConnection | undefined;
    onDidChange(): void;
}): {
    read: (directory: SourceServerDirectorySnapshot) => {
        failedPathCount: number;
        abandonedPathCount: number;
        migrationCounts: SourceServerManagementSnapshot["migrationCounts"];
    };
    invalidate: (sourceServerId?: string) => void;
    dispose(): void;
};
//# sourceMappingURL=sourceServerMigrationCounts.d.ts.map