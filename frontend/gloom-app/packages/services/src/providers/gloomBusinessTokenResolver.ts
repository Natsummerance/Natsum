import type { ApiClient } from "@gloom/shared";
import { readApiJson } from "./api/apiJson.js";

const GLOOM_BUSINESS_TOKEN_REFRESH_SKEW_MS = 5 * 60 * 1000;

interface GloomBusinessLoginEnvelope {
  code?: number;
  msg?: string;
  success?: boolean;
  data?: {
    access_token?: string;
    accessToken?: string;
    expires_in?: number;
  } | null;
}

interface CachedGloomBusinessToken {
  oauthAccessToken: string;
  accessToken: string;
  expiresAt: number;
}

interface GloomBusinessTokenResolverOptions {
  apiClient: ApiClient;
  loginUrl: string;
  timeoutMs: number;
  now?: () => number;
}

export class GloomBusinessTokenResolver {
  private readonly apiClient: ApiClient;
  private readonly loginUrl: string;
  private readonly timeoutMs: number;
  private readonly now: () => number;
  private cachedToken: CachedGloomBusinessToken | null = null;

  constructor(options: GloomBusinessTokenResolverOptions) {
    this.apiClient = options.apiClient;
    this.loginUrl = options.loginUrl;
    this.timeoutMs = options.timeoutMs;
    this.now = options.now ?? Date.now;
  }

  async resolve(oauthAccessToken: string): Promise<string> {
    const normalizedToken = oauthAccessToken.trim();
    if (!normalizedToken) {
      throw new Error("gloom_oauth_required");
    }

    const cachedToken = this.cachedToken;
    if (this.isCachedTokenValid(cachedToken, normalizedToken)) {
      return cachedToken.accessToken;
    }

    this.cachedToken = null;
    return this.exchangeBusinessToken(normalizedToken);
  }

  private isCachedTokenValid(
    cachedToken: CachedGloomBusinessToken | null,
    oauthAccessToken: string,
  ): cachedToken is CachedGloomBusinessToken {
    return Boolean(
      cachedToken &&
      cachedToken.oauthAccessToken === oauthAccessToken &&
      cachedToken.expiresAt - GLOOM_BUSINESS_TOKEN_REFRESH_SKEW_MS > this.now(),
    );
  }

  private async exchangeBusinessToken(oauthAccessToken: string): Promise<string> {
    let payload: GloomBusinessLoginEnvelope;
    try {
      payload = await readApiJson<GloomBusinessLoginEnvelope>(this.apiClient, this.loginUrl, {
        method: "POST",
        timeoutMs: this.timeoutMs,
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ token: oauthAccessToken }),
      });
    } catch {
      throw new Error("gloom_oauth_required");
    }

    if (!isSuccessfulGloomBusinessCode(payload.code) || payload.success === false) {
      throw new Error("gloom_oauth_required");
    }

    const accessToken =
      payload.data?.access_token?.trim() ?? payload.data?.accessToken?.trim() ?? "";
    if (!accessToken) {
      throw new Error("gloom_oauth_required");
    }

    const expiresIn = payload.data?.expires_in;
    if (expiresIn && Number.isFinite(expiresIn)) {
      this.cachedToken = {
        oauthAccessToken,
        accessToken,
        expiresAt: this.now() + expiresIn * 1000,
      };
    }

    return accessToken;
  }
}

function isSuccessfulGloomBusinessCode(code: unknown): boolean {
  if (code === null || code === undefined) {
    return true;
  }
  if (typeof code === "number") {
    return code === 0 || code === 200;
  }
  if (typeof code === "string") {
    return code === "0" || code === "200";
  }
  return false;
}
