import { GLOOM_CN_PROVIDER_ID } from "@gloom/shared";

const ACTIVE_PROVIDER_KEY = "oauth:active_provider";
const GLOOM_JWT_TOKEN_KEY = "gloomjwttoken";

interface GloomCnStartPlanGloomJwtCredentialService {
  load(key: string): Promise<string | null>;
}

export async function resolveGloomCnStartPlanGloomJwt(params: {
  credentialService?: GloomCnStartPlanGloomJwtCredentialService;
  provider?: { readonly apiKey?: string | null } | null;
  trustCachedGloomJwt?: boolean;
}): Promise<string> {
  const activeProvider = (await params.credentialService?.load(ACTIVE_PROVIDER_KEY))?.trim() || "";
  if (params.trustCachedGloomJwt === true || activeProvider === GLOOM_CN_PROVIDER_ID) {
    const credentialJwt = (await params.credentialService?.load(GLOOM_JWT_TOKEN_KEY))?.trim() || "";
    if (credentialJwt) {
      return credentialJwt;
    }
  }

  // gloom JWT 必须在 GloomCn OAuth callback 阶段用授权码 body 落盘。
  // Start Plan 查询余额/运行时只消费已保存的 JWT 或 provider 副本，不再用
  // GloomCn access_token 构造 provider+access_token body 临时兑换，避免 /oauth/token 400。
  return params.provider?.apiKey?.trim() || "";
}
