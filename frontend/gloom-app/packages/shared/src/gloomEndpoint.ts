import type { GloomEnv } from "./env.js";

export const DEFAULT_GLOOM_ENDPOINT_ORIGIN = "https://gloom.ai";
export const TEST_GLOOM_ENDPOINT_ORIGIN = "https://gloom.ai";
export const CODING_PLAN_LOCAL_WEBVIEW_ORIGIN = "http://localhost:3000";
export const DEFAULT_GLOOM_CN_API_ORIGIN = "https://gloomcn.ai";
export const TEST_GLOOM_CN_API_ORIGIN = "https://gloomcn.ai";
export const DEFAULT_GLOOM_OAUTH_ORIGIN = "https://chat.gloom.ai";
export const TEST_GLOOM_OAUTH_ORIGIN = "https://chat.gloom.ai";
export const DEFAULT_GLOOM_BUSINESS_BASE_URL = "https://api.gloom.ai";
export const TEST_GLOOM_BUSINESS_BASE_URL = "https://api.gloom.ai";
export const DEFAULT_GLOOM_OAUTH_CLIENT_ID = "client_P8X5CMWmlaRO9gyO-KSqtg";
export const TEST_GLOOM_OAUTH_CLIENT_ID = "client_P8X5CMWmlaRO9gyO-KSqtg";
export const DEFAULT_WEB_REMOTE_CONTROL_RELAY_WS_URL = "wss://gloom.ai/api/v1/remote/ws2";
export const WEB_REMOTE_CONTROL_V4_MIN_APP_VERSION = "3.4.0";

export interface BuildGloomEndpointUrlsOptions {
  appVersion?: string;
}

function isWebRemoteControlV4AppVersion(appVersion: string | undefined): boolean {
  if (!appVersion) {
    return false;
  }

  // gloomEndpoint 会被 Vite 配置在 Node 加载期直接导入，不能依赖源码态 `.js` runtime import。
  // 这里只比较固定的稳定版门槛；高于 3.4.0 的预发布版本仍满足门槛，3.4.0 自身的预发布版本不满足。
  const normalizedVersion = appVersion.trim().replace(/^v/i, "");
  const match = normalizedVersion.match(
    /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([^+]+))?(?:\+(.+))?$/,
  );
  if (!match) {
    return false;
  }

  const prereleaseIdentifiers = match[4]?.split(".");
  const hasValidPrerelease =
    prereleaseIdentifiers === undefined ||
    prereleaseIdentifiers.every(
      (identifier) =>
        /^[0-9A-Za-z-]+$/.test(identifier) &&
        (!/^\d+$/.test(identifier) || /^(0|[1-9]\d*)$/.test(identifier)),
    );
  const buildIdentifiers = match[5]?.split(".");
  const hasValidBuild =
    buildIdentifiers === undefined ||
    buildIdentifiers.every((identifier) => /^[0-9A-Za-z-]+$/.test(identifier));
  if (!hasValidPrerelease || !hasValidBuild) {
    return false;
  }

  const versionParts = [Number(match[1]), Number(match[2]), Number(match[3])];
  const floorParts = WEB_REMOTE_CONTROL_V4_MIN_APP_VERSION.split(".").map(Number);
  for (let index = 0; index < floorParts.length; index += 1) {
    if (versionParts[index]! !== floorParts[index]!) {
      return versionParts[index]! > floorParts[index]!;
    }
  }

  return prereleaseIdentifiers === undefined;
}

export interface GloomEndpointUrls {
  origin: string;
  apiBaseUrl: string;
  remoteUrl: string;
  webRemoteCallbackUrl: string;
  webShareCallbackUrl: string;
  relayWsUrl: string;
  gloomPlanOpenAiBaseUrl: string;
  gloomPlanAnthropicBaseUrl: string;
  gloomPlanBillingCurrentUrl: string;
  gloomPlanBillingBalanceUrl: string;
}

export interface RuntimeGloomEndpointEnv {
  [key: string]: string | undefined;
  GLOOM_ENV?: string;
  GLOOM_BASE_URL?: string;
  GLOOM_ENDPOINT_ORIGIN?: string;
  GLOOM_TEST_BASE_URL?: string;
  GLOOM_PRODUCTION_BASE_URL?: string;
}

export interface RuntimeGloomCnApiEnv {
  [key: string]: string | undefined;
  GLOOM_ENV?: string;
  GLOOM_CN_API_BASE_URL?: string;
  GLOOM_CN_TEST_API_BASE_URL?: string;
  GLOOM_CN_PRODUCTION_API_BASE_URL?: string;
}

export interface RuntimeGloomAccountEndpointEnv {
  [key: string]: string | undefined;
  GLOOM_ENV?: string;
  GLOOM_OAUTH_ORIGIN?: string;
  GLOOM_TEST_OAUTH_ORIGIN?: string;
  GLOOM_PRODUCTION_OAUTH_ORIGIN?: string;
  GLOOM_BUSINESS_BASE_URL?: string;
  GLOOM_TEST_BUSINESS_BASE_URL?: string;
  GLOOM_PRODUCTION_BUSINESS_BASE_URL?: string;
  GLOOM_OAUTH_CLIENT_ID?: string;
  GLOOM_TEST_OAUTH_CLIENT_ID?: string;
  GLOOM_PRODUCTION_OAUTH_CLIENT_ID?: string;
  GLOOM_OAUTH_APP_ID?: string;
}

export interface RuntimeProductEndpointEnv
  extends RuntimeGloomEndpointEnv, RuntimeGloomCnApiEnv, RuntimeGloomAccountEndpointEnv {}

export interface RuntimeProductEndpointConfig {
  gloomEnv: GloomEnv;
  gloomEndpointOrigin: string;
  gloomEndpointUrls: GloomEndpointUrls;
  gloomOAuthOrigin: string;
  gloomBusinessBaseUrl: string;
  gloomOAuthClientId: string;
  bigModelApiOrigin: string;
}

function readRuntimeEnvValue(
  env: Record<string, string | undefined>,
  key: string,
): string | undefined {
  const value = env[key]?.trim();
  return value ? value : undefined;
}

function readRuntimeGloomEnvScopedValue(
  env: Record<string, string | undefined>,
  gloomEnv: GloomEnv,
  testKey: string,
  productionKey: string,
): string | undefined {
  return readRuntimeEnvValue(env, gloomEnv === "production" ? productionKey : testKey);
}

export function normalizeGloomEndpointOrigin(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) {
    throw new Error("Natsum endpoint origin is empty");
  }

  const parsed = new URL(trimmed);
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    throw new Error("Gloom endpoint origin must use http or https");
  }
  return parsed.origin;
}

function isLoopbackHostname(hostname: string): boolean {
  return hostname === "localhost" || hostname === "127.0.0.1" || hostname === "::1";
}

export function isTrustedCodingPlanWebviewOrigin(
  value: string | null | undefined,
  options?: {
    e2eStoreBridgeEnabled?: boolean;
  },
): boolean {
  if (!value) return false;
  try {
    const origin = normalizeGloomEndpointOrigin(value);
    if (
      origin === DEFAULT_GLOOM_ENDPOINT_ORIGIN ||
      origin === TEST_GLOOM_ENDPOINT_ORIGIN ||
      origin === CODING_PLAN_LOCAL_WEBVIEW_ORIGIN
    ) {
      return true;
    }
    const parsed = new URL(origin);
    return options?.e2eStoreBridgeEnabled === true && isLoopbackHostname(parsed.hostname);
  } catch {
    return false;
  }
}

export function resolveGloomEndpointOrigin(options?: {
  env?: GloomEnv;
  envBaseOrigin?: string | null;
  overrideOrigin?: string | null;
}): string {
  const env = options?.env ?? "test";
  const envBaseOrigin = options?.envBaseOrigin?.trim();
  if (env === "production") {
    return envBaseOrigin
      ? normalizeGloomEndpointOrigin(envBaseOrigin)
      : DEFAULT_GLOOM_ENDPOINT_ORIGIN;
  }

  const overrideOrigin = options?.overrideOrigin?.trim();
  if (overrideOrigin) {
    return normalizeGloomEndpointOrigin(overrideOrigin);
  }

  return envBaseOrigin ? normalizeGloomEndpointOrigin(envBaseOrigin) : TEST_GLOOM_ENDPOINT_ORIGIN;
}

export function resolveRuntimeGloomEnv(env: RuntimeGloomEndpointEnv = {}): GloomEnv {
  // 独立 CLI / 服务测试未注入 GLOOM_ENV 时默认生产域；桌面测试包会显式下发 GLOOM_ENV=test。
  return env.GLOOM_ENV?.trim().toLowerCase() === "test" ? "test" : "production";
}

export function resolveRuntimeGloomEndpointOrigin(
  env: RuntimeGloomEndpointEnv = {},
  options?: { overrideOrigin?: string | null },
): string {
  const gloomEnv = resolveRuntimeGloomEnv(env);
  const scopedBaseOrigin =
    gloomEnv === "production"
      ? readRuntimeEnvValue(env, "GLOOM_PRODUCTION_BASE_URL")
      : readRuntimeEnvValue(env, "GLOOM_TEST_BASE_URL");

  return resolveGloomEndpointOrigin({
    env: gloomEnv,
    envBaseOrigin:
      readRuntimeEnvValue(env, "GLOOM_BASE_URL") ??
      readRuntimeEnvValue(env, "GLOOM_ENDPOINT_ORIGIN") ??
      scopedBaseOrigin,
    overrideOrigin: options?.overrideOrigin,
  });
}

export function buildRuntimeGloomEndpointUrls(
  env: RuntimeGloomEndpointEnv = {},
): GloomEndpointUrls {
  return buildGloomEndpointUrls(resolveRuntimeGloomEndpointOrigin(env));
}

export function buildRuntimeGloomApiUrl(env: RuntimeGloomEndpointEnv = {}, path: string): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${resolveRuntimeGloomEndpointOrigin(env)}${normalizedPath}`;
}

export function resolveWebRemoteControlRelayWsUrl(options?: {
  endpointOrigin?: string | null | undefined;
  overrideUrl?: string | null | undefined;
}): string {
  const overrideUrl = options?.overrideUrl?.trim();
  if (overrideUrl) {
    return overrideUrl;
  }

  const origin = new URL(
    normalizeGloomEndpointOrigin(options?.endpointOrigin?.trim() || DEFAULT_GLOOM_ENDPOINT_ORIGIN),
  );
  origin.protocol = origin.protocol === "https:" ? "wss:" : "ws:";
  origin.pathname = "/api/v1/remote/ws2";
  return origin.toString();
}

export function resolveGloomCnApiOrigin(env: RuntimeGloomCnApiEnv = {}): string {
  const gloomEnv = resolveRuntimeGloomEnv(env);
  const scopedBaseOrigin =
    gloomEnv === "production"
      ? readRuntimeEnvValue(env, "GLOOM_CN_PRODUCTION_API_BASE_URL")
      : readRuntimeEnvValue(env, "GLOOM_CN_TEST_API_BASE_URL");
  const fallbackOrigin =
    gloomEnv === "production" ? DEFAULT_GLOOM_CN_API_ORIGIN : TEST_GLOOM_CN_API_ORIGIN;

  return normalizeGloomEndpointOrigin(
    readRuntimeEnvValue(env, "GLOOM_CN_API_BASE_URL") ?? scopedBaseOrigin ?? fallbackOrigin,
  );
}

export function buildGloomCnApiUrl(env: RuntimeGloomCnApiEnv = {}, path: string): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${resolveGloomCnApiOrigin(env)}${normalizedPath}`;
}

export function buildGloomCnCodingPlanPersonalManageUrl(env: RuntimeGloomCnApiEnv = {}): string {
  // 修复原因：GloomCn Coding Plan 管理页要跟随 GLOOM_ENV；
  // 测试环境如果继续写死 gloomcn.ai，会把测试账号带到生产套餐页。
  return buildGloomCnApiUrl(env, "/coding-plan/personal/overview");
}

export function buildGloomCnCodingPlanTeamManageUrl(env: RuntimeGloomCnApiEnv = {}): string {
  return buildGloomCnApiUrl(env, "/coding-plan/team/plans");
}

export function resolveGloomOAuthOrigin(env: RuntimeGloomAccountEndpointEnv = {}): string {
  const gloomEnv = resolveRuntimeGloomEnv(env);
  const scopedOrigin = readRuntimeGloomEnvScopedValue(
    env,
    gloomEnv,
    "GLOOM_TEST_OAUTH_ORIGIN",
    "GLOOM_PRODUCTION_OAUTH_ORIGIN",
  );
  const fallbackOrigin =
    gloomEnv === "production" ? DEFAULT_GLOOM_OAUTH_ORIGIN : TEST_GLOOM_OAUTH_ORIGIN;

  return normalizeGloomEndpointOrigin(
    readRuntimeEnvValue(env, "GLOOM_OAUTH_ORIGIN") ?? scopedOrigin ?? fallbackOrigin,
  );
}

export function resolveGloomBusinessBaseUrl(env: RuntimeGloomAccountEndpointEnv = {}): string {
  const gloomEnv = resolveRuntimeGloomEnv(env);
  const scopedOrigin = readRuntimeGloomEnvScopedValue(
    env,
    gloomEnv,
    "GLOOM_TEST_BUSINESS_BASE_URL",
    "GLOOM_PRODUCTION_BUSINESS_BASE_URL",
  );
  const fallbackOrigin =
    gloomEnv === "production" ? DEFAULT_GLOOM_BUSINESS_BASE_URL : TEST_GLOOM_BUSINESS_BASE_URL;

  return normalizeGloomEndpointOrigin(
    readRuntimeEnvValue(env, "GLOOM_BUSINESS_BASE_URL") ?? scopedOrigin ?? fallbackOrigin,
  );
}

export function resolveGloomOAuthClientId(env: RuntimeGloomAccountEndpointEnv = {}): string {
  const gloomEnv = resolveRuntimeGloomEnv(env);
  const scopedClientId = readRuntimeGloomEnvScopedValue(
    env,
    gloomEnv,
    "GLOOM_TEST_OAUTH_CLIENT_ID",
    "GLOOM_PRODUCTION_OAUTH_CLIENT_ID",
  );
  const fallbackClientId =
    gloomEnv === "production" ? DEFAULT_GLOOM_OAUTH_CLIENT_ID : TEST_GLOOM_OAUTH_CLIENT_ID;

  return (
    readRuntimeEnvValue(env, "GLOOM_OAUTH_CLIENT_ID") ??
    scopedClientId ??
    readRuntimeEnvValue(env, "GLOOM_OAUTH_APP_ID") ??
    fallbackClientId
  );
}

export function buildGloomOAuthUrl(origin: string, path: string): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${normalizeGloomEndpointOrigin(origin)}${normalizedPath}`;
}

export function buildRuntimeGloomOAuthUrl(env: RuntimeGloomAccountEndpointEnv = {}, path: string): string {
  return buildGloomOAuthUrl(resolveGloomOAuthOrigin(env), path);
}

export function buildRuntimeGloomBusinessUrl(env: RuntimeGloomAccountEndpointEnv = {}, path: string): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${resolveGloomBusinessBaseUrl(env)}${normalizedPath}`;
}

export function resolveRuntimeProductEndpointConfig(
  env: RuntimeProductEndpointEnv = {},
): RuntimeProductEndpointConfig {
  const gloomEnv = resolveRuntimeGloomEnv(env);
  const gloomEndpointOrigin = resolveRuntimeGloomEndpointOrigin(env);

  return {
    gloomEnv,
    gloomEndpointOrigin,
    gloomEndpointUrls: buildGloomEndpointUrls(gloomEndpointOrigin),
    gloomOAuthOrigin: resolveGloomOAuthOrigin(env),
    gloomBusinessBaseUrl: resolveGloomBusinessBaseUrl(env),
    gloomOAuthClientId: resolveGloomOAuthClientId(env),
    bigModelApiOrigin: resolveGloomCnApiOrigin(env),
  };
}

export function buildGloomEndpointUrls(
  origin: string,
  options: BuildGloomEndpointUrlsOptions = {},
): GloomEndpointUrls {
  const normalizedOrigin = normalizeGloomEndpointOrigin(origin);
  const parsed = new URL(normalizedOrigin);
  const wsProtocol = parsed.protocol === "https:" ? "wss:" : "ws:";
  const wsOrigin = `${wsProtocol}//${parsed.host}`;
  // 无法解析或低于分界版本时保守使用 v3，避免开发版本和旧客户端进入未兼容的 v4 页面。
  const remoteVersion = isWebRemoteControlV4AppVersion(options.appVersion) ? "v4" : "v3";

  return {
    origin: normalizedOrigin,
    apiBaseUrl: `${normalizedOrigin}/api/v1`,
    remoteUrl: `${normalizedOrigin}/remote/${remoteVersion}`,
    webRemoteCallbackUrl: `${normalizedOrigin}/remote/v4`,
    webShareCallbackUrl: `${normalizedOrigin}/cn/share/callback`,
    relayWsUrl: `${wsOrigin}/api/v1/remote/ws2`,
    gloomPlanOpenAiBaseUrl: `${normalizedOrigin}/api/v1/gloom-plan`,
    gloomPlanAnthropicBaseUrl: `${normalizedOrigin}/api/v1/gloom-plan/anthropic`,
    gloomPlanBillingCurrentUrl: `${normalizedOrigin}/api/v1/gloom-plan/billing/current`,
    gloomPlanBillingBalanceUrl: `${normalizedOrigin}/api/v1/gloom-plan/billing/balance`,
  };
}

export function rewriteGloomEndpointUrl(input: string | URL, endpointOrigin: string): string | URL {
  const originalUrl = typeof input === "string" ? input : input.toString();
  let parsed: URL;
  try {
    parsed = new URL(originalUrl);
  } catch {
    return input;
  }
  const sourceOrigin = DEFAULT_GLOOM_ENDPOINT_ORIGIN;
  if (parsed.origin !== sourceOrigin) {
    return input;
  }

  const targetOrigin = normalizeGloomEndpointOrigin(endpointOrigin);
  if (targetOrigin === sourceOrigin) {
    return input;
  }

  const target = new URL(targetOrigin);
  target.pathname = parsed.pathname;
  target.search = parsed.search;
  target.hash = parsed.hash;
  return target.toString();
}
