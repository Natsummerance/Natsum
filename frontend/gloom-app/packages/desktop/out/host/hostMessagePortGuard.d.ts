import { hostIncomingMessageSchema } from "@gloom/shared";
export interface CloseableTransferredPort {
    close(): void;
}
export interface HostIncomingMessageEventLike {
    data: unknown;
    ports: readonly CloseableTransferredPort[];
}
/** schema invalid 时 transferred port 不会再被任何 ChannelServer 接管，必须就地关闭。 */
export declare function parseHostIncomingMessageEvent(event: HostIncomingMessageEventLike): ReturnType<typeof hostIncomingMessageSchema.safeParse>;
/** AttachServicePort 早于 activeServices 就绪时拒绝并关闭，避免远端 RPC 永久 pending。 */
export declare function rejectUnavailableAttachedServicePort(port: CloseableTransferredPort, servicesReady: boolean): boolean;
//# sourceMappingURL=hostMessagePortGuard.d.ts.map