import { downloadGloomBuiltinRelease, type GloomBuiltinDownloadResult } from "@gloom/provider-node";
import type { ApiClient, GloomJwtTokenResolver } from "@gloom/shared";

export interface FetchGloomBuiltinRemoteReleaseOptions {
  readonly apiClient: ApiClient;
  readonly endpointOrigin: string;
  readonly appVersion: string;
  readonly platform: string;
  readonly signal?: AbortSignal;
  readonly resolveGloomJwtToken?: GloomJwtTokenResolver;
  readonly reuseUrl?: string;
}

/** Services 仅注入既有网络装配；URL、预算与 Release 校验由 provider-node 唯一实现。 */
export async function fetchGloomBuiltinRemoteRelease(
  options: FetchGloomBuiltinRemoteReleaseOptions,
): Promise<GloomBuiltinDownloadResult> {
  return downloadGloomBuiltinRelease({
    endpointOrigin: options.endpointOrigin,
    appVersion: options.appVersion,
    platform: options.platform,
    signal: options.signal,
    resolveGloomJwtToken: options.resolveGloomJwtToken,
    request: (url, init) => options.apiClient.request(url, init),
    ...(options.reuseUrl ? { reuseUrl: options.reuseUrl } : {}),
  });
}
