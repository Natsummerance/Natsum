import { type ConnectionProfile, type RemoteTarget, type SourceServerOperationLog } from "@gloom/shared";
import type { TransportContext } from "@gloom/server/source-server";
/** Host 内唯一日志历史；连接/更新/停止/重启共用，Renderer 的订阅仅作为查询失效通知。 */
export declare class SourceServerOperationLogs {
    private readonly now;
    private sequence;
    private readonly profileKeys;
    private readonly operations;
    private readonly emitter;
    readonly onDidAppend: any;
    constructor(now: () => number);
    read(profile: Pick<ConnectionProfile, "profileId" | "sourceServerId">): SourceServerOperationLog[];
    removeProfile(profileId: string): void;
    run<T extends {
        sourceServerId: string;
        profileId: string;
    }>(operation: SourceServerOperationLog["operation"], profile: ConnectionProfile, target: RemoteTarget, context: TransportContext | undefined, task: (context: TransportContext) => Promise<T>): Promise<T>;
    dispose(): void;
}
//# sourceMappingURL=sourceServerOperationLogs.d.ts.map