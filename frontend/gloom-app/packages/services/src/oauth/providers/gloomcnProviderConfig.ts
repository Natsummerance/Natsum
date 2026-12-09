import { GLOOM_CN_PROVIDER_ID, buildGloomCnApiUrl } from "@gloom/shared";
import type { OAuthProviderRuntimeConfig } from "../runtimeConfig.js";
import {
  buildDesktopOAuthRedirectUriFromEnv,
  buildGloomApiUrlFromEnv,
  readBoolean,
  readEnv,
} from "./configUtils.js";

const GLOOM_CN_USERINFO_PATH = "/api/biz/customer/getCustomerInfo";
const GLOOM_CN_AUTHORIZE_PATH = "/login";

export const GLOOM_CN_OAUTH_PROVIDER_CONFIG: Omit<OAuthProviderRuntimeConfig, "appSecret"> = {
  id: GLOOM_CN_PROVIDER_ID,
  displayName: "GloomCn",
  enabled: true,
  order: 0,
  authorizeUrl: "https://gloomcn.ai/login",
  tokenUrl: "https://gloom.ai/api/v1/oauth/token",
  userinfoUrl: buildGloomCnApiUrl({ GLOOM_ENV: "production" }, GLOOM_CN_USERINFO_PATH),
  appId: "gloom",
  redirectUri: "gloom://oauth/callback",
};

export function createGloomCnProviderRuntimeConfig(
  env: NodeJS.ProcessEnv,
): OAuthProviderRuntimeConfig {
  return {
    ...GLOOM_CN_OAUTH_PROVIDER_CONFIG,
    enabled: readBoolean(env, "GLOOM_CN_OAUTH_ENABLED", GLOOM_CN_OAUTH_PROVIDER_CONFIG.enabled),
    authorizeUrl:
      readEnv(env, "GLOOM_CN_OAUTH_AUTHORIZE_URL") ??
      buildGloomCnApiUrl(env, GLOOM_CN_AUTHORIZE_PATH),
    tokenUrl:
      readEnv(env, "GLOOM_CN_OAUTH_TOKEN_URL") ??
      buildGloomApiUrlFromEnv(env, "/api/v1/oauth/token"),
    userinfoUrl: resolveGloomCnUserinfoUrl(env),
    appId: readEnv(env, "GLOOM_CN_OAUTH_APP_ID") ?? GLOOM_CN_OAUTH_PROVIDER_CONFIG.appId,
    redirectUri: buildDesktopOAuthRedirectUriFromEnv(env),
    // 历史 fallback secret 已废弃，不能再把内置密钥打进运行时配置。
    // 当前 GloomCn callback 只消费 gloom OAuth token 路由，显式 appSecret 仅保留给
    // 旧接口兼容场景，缺失时必须保持 undefined。
    appSecret: readEnv(env, "GLOOM_CN_OAUTH_APP_SECRET"),
  };
}

export function resolveGloomCnUserinfoUrl(env: NodeJS.ProcessEnv): string {
  return (
    readEnv(env, "GLOOM_CN_OAUTH_USERINFO_URL") ?? buildGloomCnApiUrl(env, GLOOM_CN_USERINFO_PATH)
  );
}
