import { type RemoteTarget } from "@gloom/shared";
import { type RemoteAssetNetworkPort } from "@gloom/server/remote/remoteAssetNetwork.js";
import type { ServerReleaseAsset, SourceServerProbeResult, TransportContext } from "@gloom/server/source-server";
import type { WindowRemoteAssetDirs } from "./windowRemoteConnectionRegistry.js";
/** release 解析的调用方上下文：本机请求响应取消，本机下载按 `download` 阶段写进度（R3 §6.3）。 */
export interface SourceServerReleaseResolveOptions extends Pick<TransportContext, "signal" | "onLog"> {
    metadataOnly?: boolean;
}
export declare function resolveSourceServerReleaseAsset(...args: Parameters<typeof resolveReleaseAsset>): Promise<ServerReleaseAsset>;
declare function resolveReleaseAsset(probe: SourceServerProbeResult, remoteAssets: WindowRemoteAssetDirs, remoteTarget: Exclude<RemoteTarget, {
    kind: "server";
}>, remoteAssetNetwork?: RemoteAssetNetworkPort, options?: SourceServerReleaseResolveOptions): Promise<ServerReleaseAsset>;
export {};
//# sourceMappingURL=sourceServerReleaseResolver.d.ts.map