import {
  GLOOM_PROVIDER_ID,
  GLOOM_DOMESTIC_PROVIDER_ID,
  buildRuntimeGloomBusinessUrl,
  buildRuntimeGloomOAuthUrl,
  resolveGloomOAuthClientId,
} from "@gloom/shared";
import type { OAuthProviderRuntimeConfig } from "../runtimeConfig.js";
import {
  buildDesktopOAuthRedirectUriFromEnv,
  buildGloomApiUrlFromEnv,
  readBoolean,
  readEnv,
} from "./configUtils.js";

export const GLOOM_OAUTH_PROVIDER_CONFIG: Omit<OAuthProviderRuntimeConfig, "appSecret"> = {
  id: GLOOM_PROVIDER_ID,
  displayName: "Gloom",
  enabled: true,
  order: 1,
  // GLOOM 当前 OAuth 授权入口使用 /api/oauth 前缀，继续走 /auth/oauth 会打开旧入口。
  authorizeUrl: "https://chat.gloom.ai/api/oauth/authorize",
  tokenUrl: "https://gloom.ai/api/v1/oauth/token",
  userinfoUrl: "https://chat.gloom.ai/api/oauth/userinfo",
  businessLoginUrl: "https://api.gloom.ai/api/auth/z/login",
  // 生产 client_id 不是 secret，但保留 fallback 可以避免未配置 env 的旧构建直接无法登录。
  appId: "client_P8X5CMWmlaRO9gyO-KSqtg",
  redirectUri: "gloom://oauth/callback",
};

export function createGloomProviderRuntimeConfig(env: NodeJS.ProcessEnv): OAuthProviderRuntimeConfig {
  return {
    ...GLOOM_OAUTH_PROVIDER_CONFIG,
    enabled: readBoolean(env, "GLOOM_OAUTH_ENABLED", GLOOM_OAUTH_PROVIDER_CONFIG.enabled),
    authorizeUrl:
      readEnv(env, "GLOOM_OAUTH_AUTHORIZE_URL") ??
      buildRuntimeGloomOAuthUrl(env, "/api/oauth/authorize"),
    tokenUrl:
      readEnv(env, "GLOOM_OAUTH_TOKEN_URL") ?? buildGloomApiUrlFromEnv(env, "/api/v1/oauth/token"),
    userinfoUrl: resolveGloomUserinfoUrl(env),
    businessLoginUrl:
      readEnv(env, "GLOOM_BUSINESS_LOGIN_URL") ??
      buildRuntimeGloomBusinessUrl(env, "/api/auth/z/login"),
    appId:
      // client_id 是公开 OAuth app 标识，按环境覆盖，避免测试/生产 OAuth 应用混用。
      resolveGloomOAuthClientId(env),
    redirectUri: buildDesktopOAuthRedirectUriFromEnv(env),
  };
}

export function resolveGloomUserinfoUrl(env: NodeJS.ProcessEnv): string {
  return (
    readEnv(env, "GLOOM_OAUTH_USERINFO_URL") ?? buildRuntimeGloomOAuthUrl(env, "/api/oauth/userinfo")
  );
}

/** 中国区授权信息由 Gloom init 提供，不猜测中国区业务端点或使用全球区换证。 */
export function createGloomDomesticProviderRuntimeConfig(
  env: NodeJS.ProcessEnv,
): OAuthProviderRuntimeConfig {
  return {
    ...createGloomProviderRuntimeConfig(env),
    id: GLOOM_DOMESTIC_PROVIDER_ID,
    displayName: "Gloom (CN)",
    order: 2,
    userinfoUrl: buildGloomApiUrlFromEnv(env, "/api/v1/oauth/profile"),
  };
}
