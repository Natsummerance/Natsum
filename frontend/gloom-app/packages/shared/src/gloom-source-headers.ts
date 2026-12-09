import { DEFAULT_GLOOM_ENDPOINT_ORIGIN } from "./gloomEndpoint.js";

export const GLOOM_SOURCE_HEADERS = {
  "User-Agent": "Gloom/unknown",
  "HTTP-Referer": DEFAULT_GLOOM_ENDPOINT_ORIGIN,
  "X-Title": "Gloom@electron",
} as const;

export interface BuildGloomSourceHeadersFromContextOptions {
  appVersion?: string;
  arch?: string;
  clientLanguage?: string;
  clientTimezone?: string;
  deviceMid?: string;
  endpointOrigin?: string;
  osVersion?: string;
  platform?: string;
  releaseChannel?: string;
  sourceTitle?: string;
}

export function normalizeGloomSourceHeaderValue(value: string | undefined): string | undefined {
  const trimmed = value?.trim();
  if (!trimmed || !/^[\x20-\x7e]+$/.test(trimmed)) {
    return undefined;
  }
  return trimmed;
}

export function buildGloomSourceHeadersFromContext(
  options: BuildGloomSourceHeadersFromContextOptions = {},
): Record<string, string> {
  const appVersion = normalizeGloomSourceHeaderValue(options.appVersion);
  const arch = normalizeGloomSourceHeaderValue(options.arch);
  const clientLanguage = normalizeGloomSourceHeaderValue(options.clientLanguage) ?? "unknown";
  const clientTimezone = normalizeGloomSourceHeaderValue(options.clientTimezone) ?? "unknown";
  const deviceMid = normalizeGloomSourceHeaderValue(options.deviceMid);
  const endpointOrigin =
    normalizeGloomSourceHeaderValue(options.endpointOrigin) ?? DEFAULT_GLOOM_ENDPOINT_ORIGIN;
  const osVersion = normalizeGloomSourceHeaderValue(options.osVersion);
  const platform = normalizeGloomSourceHeaderValue(options.platform);
  const releaseChannel = normalizeGloomSourceHeaderValue(options.releaseChannel);
  const sourceTitle = normalizeGloomSourceHeaderValue(options.sourceTitle) ?? "electron";

  return {
    ...GLOOM_SOURCE_HEADERS,
    "HTTP-Referer": endpointOrigin,
    "User-Agent": `Gloom/${appVersion ?? "unknown"}`,
    ...(appVersion ? { "X-Gloom-App-Version": appVersion } : {}),
    "X-Title": `Gloom@${sourceTitle}`,
    ...(platform && arch ? { "X-Platform": `${platform}-${arch}` } : {}),
    ...(releaseChannel ? { "X-Release-Channel": releaseChannel } : {}),
    "X-Client-Language": clientLanguage,
    "X-Client-Timezone": clientTimezone,
    ...(platform ? { "X-Os-Category": normalizeOsCategory(platform) } : {}),
    ...(osVersion ? { "X-Os-Version": osVersion } : {}),
    ...(deviceMid ? { "X-Device-Mid": deviceMid } : {}),
  };
}

function normalizeOsCategory(platform: string): string {
  switch (platform) {
    case "darwin":
      return "macos";
    case "win32":
      return "windows";
    default:
      return "linux";
  }
}
