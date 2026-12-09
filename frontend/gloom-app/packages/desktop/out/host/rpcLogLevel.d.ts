type RpcLogLevel = "debug" | "info" | "warn";
/**
 * host 之前把 RPC 日志统一走 error，主日志里看起来像所有 RPC 都失败了。
 * 这里按消息内容做最小分级：FAIL 记 warn，高频输出轮询成功记 debug，其余记 info。
 */
export declare function resolveRpcLogLevel(message: string, ...args: unknown[]): RpcLogLevel;
export {};
//# sourceMappingURL=rpcLogLevel.d.ts.map