import { IGloomAgentService, type IBotsService, type ServiceCollection } from "@gloom/services";
import type { WindowHostAttachmentScope } from "@gloom/shared";
/** 反向请求必须属于发起它的物理连接，并仍绑定当前 logical session，不能只比较文件路径。 */
export declare function createWindowTopicResourceRelay(deps: {
    getPeerAgentService(): IGloomAgentService | undefined;
    resolveServices(scope: WindowHostAttachmentScope): ServiceCollection;
    getBots(): IBotsService | undefined;
}): any;
//# sourceMappingURL=windowTopicResourceRelay.d.ts.map