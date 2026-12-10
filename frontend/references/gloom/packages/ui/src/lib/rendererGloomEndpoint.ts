import {
  buildRuntimeGloomEndpointUrls,
  GLOOM_ENV,
  type RuntimeGloomEndpointEnv,
} from "@gloom/shared";

interface RendererImportMetaEnv {
  VITE_GLOOM_BASE_URL?: string;
  VITE_GLOOM_ENDPOINT_ORIGIN?: string;
}

function readRendererImportMetaEnv(): RendererImportMetaEnv {
  return ((import.meta as ImportMeta & { env?: RendererImportMetaEnv }).env ??
    {}) as RendererImportMetaEnv;
}

export function createRendererGloomEndpointEnv(
  env: RendererImportMetaEnv = readRendererImportMetaEnv(),
): RuntimeGloomEndpointEnv {
  return {
    GLOOM_ENV,
    // UI 侧的 gloom-plan 占位 provider 以前只看 GLOOM_ENV，
    // 没有消费 Vite 注入的 base url，导致自定义测试域名时 renderer 和 host/service 可能不一致。
    GLOOM_BASE_URL: env.VITE_GLOOM_BASE_URL,
    GLOOM_ENDPOINT_ORIGIN: env.VITE_GLOOM_ENDPOINT_ORIGIN,
  };
}

export const RENDERER_GLOOM_ENDPOINT_URLS = buildRuntimeGloomEndpointUrls(
  createRendererGloomEndpointEnv(),
);
