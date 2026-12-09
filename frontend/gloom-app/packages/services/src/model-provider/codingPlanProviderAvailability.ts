/* eslint-disable max-lines -- Coding Plan 登录、订阅与 Start/Coding 互斥校验需要集中维护，拆散会让系统禁用原因更难追踪。 */
import {
  ApiError,
  GLOOM_CN_PROVIDER_ID,
  buildGloomCnApiUrl,
  buildRuntimeGloomBusinessUrl,
  resolveGloomCnApiOrigin,
  GLOOM_PROVIDER_ID,
  type ApiClient,
  type ProviderFamilyDomain,
  type ProviderFamilyConnectionSelectionSettings,
} from "@gloom/shared";
import type {
  OAuthAccountMaterial,
  OAuthStartPlanMaterial,
} from "#src/oauth/repo/oauthCredentialRepo.js";
import { type GloomCnTeamPlanBizContext } from "#src/gloomcn/teamPlanApiKey.js";
import {
  fetchPersonalCodingPlanEntitlement,
  fetchTeamCodingPlanEntitlement,
} from "#src/gloomcn/codingPlanEntitlement.js";
import { createServiceLogger } from "#src/logger/serviceLogger.js";
import { readApiJson } from "../providers/api/apiJson.js";
import { resolveGloomCnStartPlanGloomJwt } from "./gloomcnStartPlanGloomJwt.js";
import {
  buildGloomStartPlanBalanceUrl,
  fetchGloomStartPlanBalanceEnvelope,
  resolveGloomStartPlanBalanceModelIds,
  type GloomStartPlanBalanceEnvelope,
} from "./gloomStartPlanBilling.js";
import {
  createGloomCnLoginAuthHeaders,
  createGloomLoginAuthHeaders,
} from "../coding-plan-subscription/gloomcnCodingPlanSubscriptionProvider.js";

const REQUEST_TIMEOUT_MS = 15_000;
const log = createServiceLogger("coding-plan-availability");
const GLOOM_CN_SUBSCRIPTION_LIST_PATH = "/api/biz/subscription/list";

const GLOOM_JWT_TOKEN_KEY = "gloomjwttoken";

export type CodingPlanUnavailableReason =
  | "coding_plan_not_authenticated"
  | "coding_plan_not_connected"
  | "coding_plan_auth_failed"
  | "coding_plan_not_entitled";

function buildGloomSubscriptionListUrl(): string {
  // GLOOM 测试环境业务 token 只能请求配置的 GLOOM Business origin。
  // availability 校验必须和 OAuth business login 共用同一套 GLOOM_ENV 域名分流，只允许 origin 不同。
  return buildRuntimeGloomBusinessUrl(process.env, "/api/biz/subscription/list");
}

interface CodingPlanAvailabilityCredentialService {
  load(key: string): Promise<string | null>;
}

interface CodingPlanAvailabilityContext {
  apiClient?: ApiClient;
  accountMaterial?: OAuthAccountMaterial | null;
  /** Start 只用共享 Gloom JWT；与付费套餐材料分开，无关联的国内账号也能解析。 */
  startPlanMaterial?: OAuthStartPlanMaterial | null;
  credentialService?: CodingPlanAvailabilityCredentialService;
  providerFamilyConnectionSelections?: ProviderFamilyConnectionSelectionSettings;
}

interface GloomCnCustomerInfoEnvelope {
  code?: number;
  success?: boolean;
  msg?: string;
  data?: GloomCnCustomerInfo | null;
}

interface GloomCnCustomerInfo {
  organizations?: Array<{
    organizationId?: string | null;
    projects?: Array<{
      projectId?: string | null;
      projectType?: number | string | null;
    }> | null;
  }> | null;
}

interface GloomStartPlanPlan {
  plan_id?: string | null;
  name?: string | null;
  status?: string | null;
  starts_at?: number | string | null;
  ends_at?: number | string | null;
  entitlements?: Array<{
    period?: string | null;
  }>;
}

export type CodingPlanAvailabilityResult =
  | { kind: "available"; models?: readonly string[] }
  | { kind: "pending"; effectiveAt: number; models: readonly string[] }
  | { kind: "unavailable"; reason: CodingPlanUnavailableReason }
  | { kind: "unknown" };

export interface CodingPlanAvailabilityProvider {
  readonly providerId: string;
  readonly family: ProviderFamilyDomain;
  readonly planKind: "start-plan" | "individual-coding-plan" | "team-coding-plan";
  readonly apiKey?: string | null;
}

export async function validateCodingPlanProviderAvailability(
  provider: CodingPlanAvailabilityProvider,
  context: CodingPlanAvailabilityContext,
): Promise<CodingPlanAvailabilityResult> {
  if (!context.apiClient) {
    return { kind: "unknown" };
  }

  if (provider.planKind === "start-plan") {
    return validateStartPlanAvailability(provider, context);
  }

  if (provider.planKind !== "individual-coding-plan") {
    return { kind: "unknown" };
  }

  if (provider.family === "gloom") {
    return validateSubscriptionListAvailability(provider, context, buildGloomSubscriptionListUrl());
  }

  return validateSubscriptionListAvailability(
    provider,
    context,
    buildGloomCnApiUrl(process.env, GLOOM_CN_SUBSCRIPTION_LIST_PATH),
  );
}

export async function validateGloomAccountProviderAvailability(
  providers: readonly CodingPlanAvailabilityProvider[],
  context: CodingPlanAvailabilityContext,
): Promise<Partial<Record<string, CodingPlanAvailabilityResult>>> {
  const startProvider = findAvailabilityProvider(providers, "gloom", "start-plan");
  const individualProvider = findAvailabilityProvider(providers, "gloom", "individual-coding-plan");
  const teamProvider = findAvailabilityProvider(providers, "gloom", "team-coding-plan");
  return validateFamilyAccountProviders({
    family: "gloom",
    context,
    startProvider,
    individualProvider,
    teamProvider,
  });
}

export async function validateGloomCnAccountProviderAvailability(
  providers: readonly CodingPlanAvailabilityProvider[],
  context: CodingPlanAvailabilityContext,
): Promise<Partial<Record<string, CodingPlanAvailabilityResult>>> {
  const startProvider = findAvailabilityProvider(providers, "gloomcn", "start-plan");
  const individualProvider = findAvailabilityProvider(
    providers,
    "gloomcn",
    "individual-coding-plan",
  );
  const teamProvider = findAvailabilityProvider(providers, "gloomcn", "team-coding-plan");
  return validateFamilyAccountProviders({
    family: "gloomcn",
    context,
    startProvider,
    individualProvider,
    teamProvider,
  });
}

function findAvailabilityProvider(
  providers: readonly CodingPlanAvailabilityProvider[],
  family: ProviderFamilyDomain,
  planKind: CodingPlanAvailabilityProvider["planKind"],
): CodingPlanAvailabilityProvider | undefined {
  return providers.find((provider) => provider.family === family && provider.planKind === planKind);
}

async function validateFamilyAccountProviders(params: {
  family: ProviderFamilyDomain;
  context: CodingPlanAvailabilityContext;
  startProvider?: CodingPlanAvailabilityProvider;
  individualProvider?: CodingPlanAvailabilityProvider;
  teamProvider?: CodingPlanAvailabilityProvider;
}): Promise<Partial<Record<string, CodingPlanAvailabilityResult>>> {
  const unavailable = {
    kind: "unavailable" as const,
    reason: "coding_plan_not_connected" as const,
  };
  const result: Record<string, CodingPlanAvailabilityResult> = {};
  for (const provider of [params.startProvider, params.individualProvider, params.teamProvider]) {
    if (provider) result[provider.providerId] = unavailable;
  }

  const selection = params.context.providerFamilyConnectionSelections?.[params.family];
  // Start Plan 是独立权益：即使当前连接仍是个人/Team Coding Plan，也必须单独查询，
  // 否则领取后待生效或已拥有的 Start Plan 会被错误地当成“未连接”，设置页无法展示。
  if (params.startProvider) {
    result[params.startProvider.providerId] = await validateStartPlanAvailability(
      params.startProvider,
      params.context,
    );
  }
  // 个人订阅和 Start 独立查询，不以当前选中状态代替权益。Team 必须有具体项目身份。
  if (params.individualProvider) {
    result[params.individualProvider.providerId] = await validateCodingPlanProviderAvailability(
      params.individualProvider,
      params.context,
    );
  }
  if (selection?.kind === "team-coding-plan" && params.teamProvider) {
    result[params.teamProvider.providerId] = await validateSelectedTeamPlanAvailability(
      params.family,
      params.context,
    );
  } else if (params.teamProvider) {
    result[params.teamProvider.providerId] = { kind: "unknown" };
  }
  return result;
}

// gloom/gloomcn Team Plan 对称化。原硬编码 gloomcn host/token/header，
// gloom team plan 永远不校验 customerInfo（被移出团队也不禁用）。
// 泛化为 family-aware：按 family 选 host（gloom 用配置的 GLOOM Business origin）、token（oauth:gloom:）、header（Bearer）。
// 已验证 gloom 域名 getCustomerInfo 返回结构与 gloomcn 同构（organizations/projects）。
async function validateSelectedTeamPlanAvailability(
  family: ProviderFamilyDomain,
  context: CodingPlanAvailabilityContext,
): Promise<CodingPlanAvailabilityResult> {
  if (!context.apiClient) {
    return { kind: "unknown" };
  }
  const selectedTeamContext = resolveSelectedTeamContext(
    family,
    context.providerFamilyConnectionSelections,
  );
  if (!selectedTeamContext) {
    return { kind: "unknown" };
  }
  const { projectId } = selectedTeamContext;
  const oauthProvider = family === "gloom" ? GLOOM_PROVIDER_ID : GLOOM_CN_PROVIDER_ID;
  const token =
    context.accountMaterial !== undefined
      ? context.accountMaterial?.accessToken
      : (await context.credentialService?.load(`oauth:${oauthProvider}:access_token`))?.trim();
  if (!token) {
    return { kind: "unavailable", reason: "coding_plan_not_connected" };
  }
  const gloomJwtToken =
    context.accountMaterial !== undefined
      ? context.accountMaterial?.gloomJwtToken
      : (await context.credentialService?.load(GLOOM_JWT_TOKEN_KEY))?.trim();
  // GloomCn 旧版本可能把 gloomjwttoken 误写进 oauth access token；
  // 但 Gloom 的 business JWT 本身就是合法 Bearer token，不能套用这个 stale-token 防御。
  if (family === "gloomcn" && gloomJwtToken && token === gloomJwtToken) {
    return { kind: "unavailable", reason: "coding_plan_not_connected" };
  }

  try {
    // gloom 走 buildRuntimeGloomBusinessUrl（测试环境配置的 GLOOM Business origin），
    // gloomcn 走 resolveGloomCnApiOrigin。路径 /api/biz/customer/getCustomerInfo 两边同构。
    const host =
      family === "gloom"
        ? buildRuntimeGloomBusinessUrl(process.env, "")
        : resolveGloomCnApiOrigin(process.env);
    const authHeaders =
      family === "gloom" ? createGloomLoginAuthHeaders(token) : createGloomCnLoginAuthHeaders(token);
    const payload = await readApiJson<GloomCnCustomerInfoEnvelope>(
      context.apiClient!,
      `${host}/api/biz/customer/getCustomerInfo`,
      {
        method: "GET",
        timeoutMs: REQUEST_TIMEOUT_MS,
        headers: authHeaders,
      },
    );
    if (!isSuccessfulBusinessEnvelope(payload)) return { kind: "unknown" };
    if (!Array.isArray(payload.data?.organizations)) return { kind: "unknown" };
    const resolvedTeamContext = resolveGloomCnTeamProjectContext(
      payload.data,
      selectedTeamContext,
    );
    log.info(undefined, "Team Plan 入口项目校验完成", {
      family,
      projectId,
      organizationId: selectedTeamContext.organizationId,
      hasSelectedTeamProject: Boolean(resolvedTeamContext),
      organizationCount: payload.data?.organizations?.length ?? 0,
    });
    if (!resolvedTeamContext) {
      return { kind: "unavailable", reason: "coding_plan_not_entitled" };
    }
    return validateTeamPlanSubscriptionAvailability({
      apiClient: context.apiClient,
      authorization: token,
      family,
      host,
      teamContext: resolvedTeamContext,
    });
  } catch (error) {
    log.warn(undefined, "Team Plan 入口项目校验失败", {
      family,
      error: error instanceof Error ? error.message : String(error),
      projectId,
      status: error instanceof ApiError ? error.status : null,
    });
    return classifyAvailabilityError(error);
  }
}

async function validateTeamPlanSubscriptionAvailability(params: {
  apiClient: ApiClient;
  authorization: string;
  family: ProviderFamilyDomain;
  host: string;
  teamContext: GloomCnTeamPlanBizContext;
}): Promise<CodingPlanAvailabilityResult> {
  try {
    const result = await fetchTeamCodingPlanEntitlement({
      ...params,
      authorization:
        params.family === "gloom" ? `Bearer ${params.authorization}` : params.authorization,
      timeoutMs: REQUEST_TIMEOUT_MS,
    });
    return result.kind === "unavailable"
      ? { kind: "unavailable", reason: "coding_plan_not_entitled" }
      : { kind: result.kind };
  } catch (error) {
    return classifyAvailabilityError(error);
  }
}

// gloom/gloomcn Team Plan 对称化。原仅解析 gloomcn selectedKey，
// gloom team key 永远返回 null（availability 不校验 gloom team project）。
// 泛化为 family-aware，按 family 读对应 selectedKey bucket + family-aware parse。
function resolveSelectedTeamContext(
  family: ProviderFamilyDomain,
  selections: ProviderFamilyConnectionSelectionSettings | null | undefined,
): {
  organizationId: string | null;
  projectId: string;
} | null {
  const selection = selections?.[family];
  if (selection?.kind !== "team-coding-plan") return null;
  return {
    organizationId: selection.organizationId,
    projectId: selection.projectId,
  };
}

function resolveGloomCnTeamProjectContext(
  customerInfo: GloomCnCustomerInfo | null | undefined,
  selectedContext: {
    organizationId: string | null;
    projectId: string;
  },
): GloomCnTeamPlanBizContext | null {
  for (const organization of customerInfo?.organizations ?? []) {
    const organizationId = organization.organizationId?.trim() ?? "";
    if (selectedContext.organizationId && organizationId !== selectedContext.organizationId) {
      continue;
    }
    for (const project of organization.projects ?? []) {
      if (
        project.projectId?.trim() === selectedContext.projectId &&
        String(project.projectType ?? "").trim() === "2" &&
        organizationId
      ) {
        return {
          organizationId,
          projectId: selectedContext.projectId,
        };
      }
    }
  }
  return null;
}

async function validateSubscriptionListAvailability(
  provider: CodingPlanAvailabilityProvider,
  context: CodingPlanAvailabilityContext,
  url: string,
): Promise<CodingPlanAvailabilityResult> {
  // 账号凭据已是三段 PAT；旧手工 Key 归一化会按 id.secret 截掉签名。
  const authorization = (provider.apiKey ?? "")
    .trim()
    .replace(/^Bearer\s+/i, "")
    .trim();
  // 请求期 Token 尚未准备好只能表示权益未知；不能用凭据缺失证明未订阅。
  if (!authorization) return { kind: "unknown" };
  try {
    const result = await fetchPersonalCodingPlanEntitlement({
      apiClient: context.apiClient!,
      authorization,
      url,
      timeoutMs: REQUEST_TIMEOUT_MS,
    });
    return result.kind === "unavailable"
      ? { kind: "unavailable", reason: "coding_plan_not_entitled" }
      : { kind: result.kind };
  } catch (error) {
    return classifyAvailabilityError(error);
  }
}

interface StartPlanAuthorization {
  value: string;
  missingReason: CodingPlanUnavailableReason;
}

async function validateStartPlanAvailability(
  provider: CodingPlanAvailabilityProvider,
  context: CodingPlanAvailabilityContext,
): Promise<CodingPlanAvailabilityResult> {
  const authorization = await resolveStartPlanAuthorization(provider, context);
  if (!authorization.value) {
    return {
      kind: "unavailable",
      reason: authorization.missingReason,
    };
  }

  try {
    const startedAt = Date.now();
    // billing/current 已废弃，balance 的 data.plans 是 Start Plan 可用性权威来源。
    // availability 只请求一次 balance，避免冷启动在入口校验阶段重复打旧 current 接口。
    const payload = await fetchGloomStartPlanBalanceEnvelope(context.apiClient!, authorization.value);
    const activeStartPlan = hasActiveStartPlan(payload.data?.plans);
    log.info(undefined, "billing/balance 请求完成", {
      durationMs: Date.now() - startedAt,
      hasActiveStartPlan: activeStartPlan,
      msg: payload.msg ?? null,
      payload,
      planCount: payload.data?.plans?.length ?? 0,
      plans: summarizeStartPlans(payload.data?.plans),
      providerId: provider.providerId,
      success: isSuccessfulBusinessEnvelope(payload),
      url: buildGloomStartPlanBalanceUrl(),
      code: payload.code ?? null,
    });
    return resolveStartPlanBalanceAvailability(payload);
  } catch (error) {
    log.warn(undefined, "billing/balance 请求失败", {
      error: error instanceof Error ? error.message : String(error),
      providerId: provider.providerId,
      responseHeaders: error instanceof ApiError ? (error.responseHeaders ?? null) : null,
      status: error instanceof ApiError ? error.status : null,
      url: buildGloomStartPlanBalanceUrl(),
    });
    return classifyAvailabilityError(error);
  }
}

async function resolveStartPlanAuthorization(
  provider: CodingPlanAvailabilityProvider,
  context: CodingPlanAvailabilityContext,
): Promise<StartPlanAuthorization> {
  if (context.startPlanMaterial !== undefined) {
    const jwt = context.startPlanMaterial?.gloomJwtToken;
    return { value: jwt ? `Bearer ${jwt}` : "", missingReason: "coding_plan_not_authenticated" };
  }
  if (provider.family === "gloomcn") {
    const gloomJwtToken = await resolveGloomCnStartPlanGloomJwt({
      credentialService: context.credentialService,
      provider,
    });
    return {
      value: gloomJwtToken ? `Bearer ${gloomJwtToken}` : "",
      missingReason: "coding_plan_not_authenticated",
    };
  }

  const credentialJwt = await loadGloomProviderConnectionGloomJwtToken(context);
  const providerJwt = (provider.apiKey ?? "")
    .trim()
    .replace(/^Bearer\s+/i, "")
    .trim();
  return {
    value: credentialJwt || providerJwt ? `Bearer ${credentialJwt || providerJwt}` : "",
    missingReason: "coding_plan_not_authenticated",
  };
}

function resolveStartPlanBalanceAvailability(
  payload: GloomStartPlanBalanceEnvelope,
): CodingPlanAvailabilityResult {
  if (!isSuccessfulBusinessEnvelope(payload)) {
    return { kind: "unavailable", reason: "coding_plan_auth_failed" };
  }
  if (!hasActiveStartPlan(payload.data?.plans)) {
    return { kind: "unavailable", reason: "coding_plan_not_entitled" };
  }
  const models = resolveGloomStartPlanBalanceModelIds(payload);
  const serverTime = payload.data?.server_time;
  const nowSeconds =
    typeof serverTime === "number" && Number.isFinite(serverTime) && serverTime >= 0
      ? serverTime
      : Date.now() / 1000;
  const effectiveTimes = (payload.data?.plans ?? [])
    .filter((plan) => plan.status?.toLowerCase() === "active")
    .flatMap((plan) =>
      plan.entitlements?.length
        ? plan.entitlements.map((entry) => entry.effective_at)
        : [plan.starts_at],
    )
    .map((value) =>
      value === null || value === undefined || value === "" ? undefined : Number(value),
    );
  // 只有明确所有权益都在未来才标 pending；缺失时间不伪造日期，模型仍由余额白名单决定。
  if (
    models.length === 0 &&
    effectiveTimes.length > 0 &&
    effectiveTimes.every(
      (value) => value !== undefined && Number.isFinite(value) && value > nowSeconds,
    )
  ) {
    return {
      kind: "pending",
      effectiveAt: Math.min(...(effectiveTimes as number[])),
      models: [],
    };
  }
  return models.length > 0
    ? { kind: "available", models: Object.freeze(models) }
    : { kind: "available" };
}

async function loadGloomProviderConnectionGloomJwtToken(
  context: CodingPlanAvailabilityContext,
): Promise<string> {
  return (await context.credentialService?.load(GLOOM_JWT_TOKEN_KEY))?.trim() || "";
}

function classifyAvailabilityError(error: unknown): CodingPlanAvailabilityResult {
  if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
    return { kind: "unavailable", reason: "coding_plan_auth_failed" };
  }
  return { kind: "unknown" };
}

function isSuccessfulBusinessEnvelope(payload: { code?: number; success?: boolean }): boolean {
  return (
    payload.success !== false &&
    (payload.code === undefined || payload.code === 0 || payload.code === 200)
  );
}

function hasActiveStartPlan(plans: GloomStartPlanPlan[] | undefined): boolean {
  return Boolean(
    plans?.some((plan) => {
      const status = plan.status?.trim().toLowerCase();
      const planId = plan.plan_id?.trim().toLowerCase();
      const name = plan.name?.trim().toLowerCase();
      // billing/balance 的 plans 真实返回的是 `plan_id=gloom-v3-start-plan`
      // 和 `name=Gloom V3 Start Plan`；只认 `name === "start plan"` 的话，
      // 已激活的 Start Plan 会被误写成 coding_plan_not_entitled。
      const identityMatches =
        !planId && !name ? true : isGloomStartPlanIdentity(planId) || isGloomStartPlanIdentity(name);
      return status === "active" && identityMatches;
    }),
  );
}

function isGloomStartPlanIdentity(value: string | null | undefined): boolean {
  if (!value) {
    return false;
  }
  return value.includes("start-plan") || value.includes("start plan");
}

function summarizeStartPlans(
  plans: GloomStartPlanPlan[] | undefined,
): Array<Pick<GloomStartPlanPlan, "name" | "plan_id" | "status">> {
  return (plans ?? []).map((plan) => ({
    name: plan.name ?? null,
    plan_id: plan.plan_id ?? null,
    status: plan.status ?? null,
  }));
}
