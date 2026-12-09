import { type IChannelServer } from "@gloom/rpc";
import { ServiceCollection, type ITerminalService, IProjectService, type ServiceExposurePolicy, type GloomAgentV4ClientMode } from "@gloom/services";
export declare function resolveWindowHostServiceExposurePolicy(clientMode: GloomAgentV4ClientMode): ServiceExposurePolicy | undefined;
export declare function exposeWindowHostAttachmentServices(params: {
    server: IChannelServer;
    services: ServiceCollection;
    clientMode: GloomAgentV4ClientMode;
    overrides?: ReadonlyMap<string, unknown>;
    attachmentScope?: {
        kind: "local" | "remote" | "source-settings";
    };
    windowServices?: ServiceCollection;
    /** 手机窗口目录与 project 频道同样叠加实时交互，避免远端 scope 下列表缺「待处理」。 */
    decorateWindowProjectService?: (service: IProjectService) => IProjectService;
}): void;
/** 手机终端属于页面 owner，不属于可随导航换代的 RPC attachment。 */
export declare function createWindowHostTerminalOwners(onCleanupError: (error: unknown) => void): {
    setOwner(id: string | null): void;
    bind(ownerId: string, scopeKey: string, base: ITerminalService): ITerminalService;
};
/** 旧客户端没有页面 owner 时按 attachment 回收，避免继续产生无主 PTY。 */
export declare function createTerminalScope(base: ITerminalService, onCleanupError: (error: unknown) => void): {
    service: ITerminalService;
    dispose(): void;
};
//# sourceMappingURL=windowHostAttachmentRpcPolicy.d.ts.map