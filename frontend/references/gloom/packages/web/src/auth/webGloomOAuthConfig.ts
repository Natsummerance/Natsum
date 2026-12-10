import type { WebGloomOAuthProviderConfig } from "./gloomWebOAuthProvider.js";
import {
  buildGloomEndpointUrls,
  DEFAULT_GLOOM_ENDPOINT_ORIGIN,
  resolveGloomCnApiOrigin,
} from "@gloom/shared";

interface WebImportMetaEnv {
  VITE_DEV_ORIGIN?: string;
  VITE_GLOOM_OAUTH_CLIENT_ID?: string;
  VITE_GLOOM_OAUTH_ORIGIN?: string;
  VITE_GLOOM_CN_OAUTH_ORIGIN?: string;
  VITE_GLOOM_CN_OAUTH_APP_ID?: string;
  VITE_GLOOM_BASE_URL?: string;
  VITE_GLOOM_ENDPOINT_ORIGIN?: string;
  VITE_WEB_REMOTE_ALLOW_DEV_RETURN_TO?: string;
}

export interface WebGloomOAuthConfig extends WebGloomOAuthProviderConfig {
  devOrigin?: string;
  shareRedirectUri: string;
  allowDevReturnToRedirect: boolean;
}

function normalizeGloomOAuthOrigin(value: string): string {
  return new URL(value.trim()).origin;
}

function buildGloomOAuthAuthorizeUrl(origin: string | undefined): string {
  return `${normalizeGloomOAuthOrigin(origin?.trim() || "https://chat.gloom.ai")}/api/oauth/authorize`;
}

/**
 * GloomCn 的授权入口。
 *
 * 必须跟随环境：测试环境写死 gloomcn.ai 会把测试账号带到生产授权页。构建期由
 * vite.config 用 resolveGloomCnApiOrigin 注入 VITE_GLOOM_CN_OAUTH_ORIGIN；这里的
 * resolveGloomCnApiOrigin({}) 只是最后兜底（等价于生产 origin）。
 */
function buildGloomCnAuthorizeUrl(origin: string | undefined): string {
  const trimmed = origin?.trim();
  return `${trimmed ? new URL(trimmed).origin : resolveGloomCnApiOrigin({})}/login`;
}

export function createWebGloomOAuthConfig(env: WebImportMetaEnv = {}): WebGloomOAuthConfig {
  const devOrigin = env.VITE_DEV_ORIGIN?.trim().replace(/\/$/, "");
  const gloomEndpointUrls = buildGloomEndpointUrls(
    env.VITE_GLOOM_BASE_URL?.trim() ||
      env.VITE_GLOOM_ENDPOINT_ORIGIN?.trim() ||
      DEFAULT_GLOOM_ENDPOINT_ORIGIN,
  );

  return {
    // GLOOM 当前 OAuth 授权入口使用 /api/oauth 前缀，继续走 /auth/oauth 会打开旧入口。
    authorizeUrl: buildGloomOAuthAuthorizeUrl(env.VITE_GLOOM_OAUTH_ORIGIN),
    tokenUrl: "/api/v1/oauth/token",
    // client_id 会出现在授权 URL 中，属于公开配置；这里允许 VITE_ 注入，但不能放 secret/token。
    clientId: env.VITE_GLOOM_OAUTH_CLIENT_ID?.trim() || "client_P8X5CMWmlaRO9gyO-KSqtg",
    gloomcnAuthorizeUrl: buildGloomCnAuthorizeUrl(env.VITE_GLOOM_CN_OAUTH_ORIGIN),
    // GloomCn 用 appId 而不是 client_id，且默认值就是桌面端在用的 "gloom"。
    gloomcnAppId: env.VITE_GLOOM_CN_OAUTH_APP_ID?.trim() || "gloom",
    redirectUri: gloomEndpointUrls.webRemoteCallbackUrl,
    shareRedirectUri: gloomEndpointUrls.webShareCallbackUrl,
    ...(devOrigin ? { devOrigin } : {}),
    allowDevReturnToRedirect: env.VITE_WEB_REMOTE_ALLOW_DEV_RETURN_TO === "true",
  };
}

const env = ((import.meta as ImportMeta & { env?: WebImportMetaEnv }).env ??
  {}) as WebImportMetaEnv;

export const WEB_GLOOM_OAUTH_CONFIG: WebGloomOAuthConfig = createWebGloomOAuthConfig(env);

export function resolveWebAuthDevReturnTo(
  config: WebGloomOAuthConfig,
  surface: "remote" | "share" = "remote",
): string | undefined {
  return config.devOrigin
    ? `${config.devOrigin}/${surface === "share" ? "share/callback" : "remote/v4"}`
    : undefined;
}
