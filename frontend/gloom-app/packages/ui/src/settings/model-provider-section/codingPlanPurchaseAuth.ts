import {
  GLOOM_CN_PROVIDER_ID,
  BUILTIN_MODEL_PROVIDER_IDS,
  isCodingPlanModelProviderId,
  isGloomCodingPlanProviderId,
  type OAuthProviderId,
  type OAuthAccountAvailability,
  GLOOM_PROVIDER_ID,
} from "@gloom/shared";
import { type CodingPlanProviderId } from "@/settings/model-provider-section/constants.js";

export type CodingPlanPurchaseAuthStatus =
  | "unknown"
  | "loading"
  | "authenticated"
  | "unauthenticated"
  | "error";

export function isCodingPlanPurchaseAuthPending(status: CodingPlanPurchaseAuthStatus): boolean {
  return status === "unknown" || status === "loading";
}

export function readCodingPlanPurchaseTokenState(availability: OAuthAccountAvailability | null) {
  if (!availability) return {};
  const gloom = availability.families.includes("gloom");
  const gloomcn = availability.families.includes("gloomcn");
  return {
    [BUILTIN_MODEL_PROVIDER_IDS.gloomIndividualCodingPlan]: gloom,
    [BUILTIN_MODEL_PROVIDER_IDS.gloomTeamCodingPlan]: gloom,
    [BUILTIN_MODEL_PROVIDER_IDS.gloomStartPlan]: gloom,
    [BUILTIN_MODEL_PROVIDER_IDS.gloomcnIndividualCodingPlan]: gloomcn,
    [BUILTIN_MODEL_PROVIDER_IDS.gloomcnTeamCodingPlan]: gloomcn,
    [BUILTIN_MODEL_PROVIDER_IDS.gloomcnStartPlan]: gloomcn,
  } satisfies Partial<Record<CodingPlanProviderId, boolean>>;
}

export function normalizeCodingPlanProviderId(
  providerId: string | null | undefined,
): CodingPlanProviderId | null {
  const normalized = providerId?.trim();
  return normalized && isCodingPlanModelProviderId(normalized)
    ? (normalized as CodingPlanProviderId)
    : null;
}

export function isCodingPlanProviderId(
  providerId: CodingPlanProviderId | null,
): providerId is CodingPlanProviderId {
  return Boolean(providerId);
}

export function resolveCodingPlanOAuthProviderId(
  providerId: CodingPlanProviderId,
): OAuthProviderId {
  return isGloomCodingPlanProviderId(providerId) ? GLOOM_PROVIDER_ID : GLOOM_CN_PROVIDER_ID;
}
