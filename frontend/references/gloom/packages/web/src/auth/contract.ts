import type { OAuthCachedSessionRestoreResult, UserInfo } from "@gloom/shared";

export type WebOAuthProviderId = "gloom" | "gloom_cn" | "gloomcn";

/** 会话归仓储所有；读取不写入，登录/退出等待持久化；订阅不携带凭据。 */
export interface WebAuthContract {
  startLogin(options?: {
    provider?: WebOAuthProviderId;
    signal?: AbortSignal;
    devReturnTo?: string;
    appReturnTo?: string;
    redirectUri?: string;
  }): Promise<void>;
  logout(): Promise<void>;
  restoreCachedSession(): Promise<UserInfo | null>;
  restoreCachedSessionState(): OAuthCachedSessionRestoreResult;
  getGloomJwtToken(): string | null;
  getSessionRevision(): string | null;
  getActiveAccount(): {
    displayName: string;
    avatarUrl?: string;
    provider: WebOAuthProviderId;
  } | null;
  subscribeSessionChange(listener: () => void): () => void;
}
export type WebAuthService = WebAuthContract;
