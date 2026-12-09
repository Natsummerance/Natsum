import { API_KEY_USAGE_SCENE, type ApiClient } from "@gloom/shared";
import { readApiJson } from "#src/providers/api/apiJson.js";

const GLOOM_CN_TEAM_PLAN_API_KEY_NAME = "gloom-team-api-key";
const GLOOM_CN_TEAM_PLAN_API_KEY_TYPE = 2;

export interface GloomCnTeamPlanBizContext {
  organizationId: string;
  projectId: string;
}

export interface GloomCnTeamPlanApiKeySummary {
  apiKey?: string | null;
  keyType?: number | null;
  name?: string | null;
}

interface GloomCnBizEnvelope<T> {
  code?: number;
  msg?: string;
  success?: boolean;
  data?: T | null;
}

export type GloomCnTeamPlanApiKeyEnsureStatus = "existing" | "created" | "missing";

export interface GloomCnTeamPlanApiKeyEnsureResult {
  apiKey: GloomCnTeamPlanApiKeySummary | null;
  diagnostics: GloomCnTeamPlanApiKeyEnsureDiagnostics;
  status: GloomCnTeamPlanApiKeyEnsureStatus;
}

export interface GloomCnTeamPlanApiKeyEnsureDiagnostics {
  create?: GloomCnBizEnvelopeDiagnostics & {
    dataHasApiKey: boolean;
    dataKeyType: number | null;
    dataName: string | null;
  };
  list: GloomCnBizEnvelopeDiagnostics & {
    apiKeyCount: number;
    usableApiKeyCount: number;
  };
}

export interface GloomCnBizEnvelopeDiagnostics {
  code: number | null;
  msg: string | null;
  success: boolean | null;
}

export function createGloomCnBizHeaders(
  authorization: string,
  teamContext?: GloomCnTeamPlanBizContext | null,
): Record<string, string> {
  const headers: Record<string, string> = {
    Authorization: authorization,
    "Content-Type": "application/json",
  };
  if (teamContext) {
    headers["gloomcn-organization"] = teamContext.organizationId;
    headers["gloomcn-project"] = teamContext.projectId;
  }
  return headers;
}

function createGloomCnTeamPlanApiKeyPayload(): {
  keyType: typeof GLOOM_CN_TEAM_PLAN_API_KEY_TYPE;
  name: typeof GLOOM_CN_TEAM_PLAN_API_KEY_NAME;
  usageScene: typeof API_KEY_USAGE_SCENE.CODING_PLAN;
} {
  return {
    name: GLOOM_CN_TEAM_PLAN_API_KEY_NAME,
    keyType: GLOOM_CN_TEAM_PLAN_API_KEY_TYPE,
    // keyType 描述团队 Key 类型，usageScene 描述编程套餐用途，两者不能互相替代。
    usageScene: API_KEY_USAGE_SCENE.CODING_PLAN,
  };
}

function isUsableGloomCnTeamPlanApiKey(item: GloomCnTeamPlanApiKeySummary): boolean {
  return (
    item.name === GLOOM_CN_TEAM_PLAN_API_KEY_NAME &&
    item.keyType === GLOOM_CN_TEAM_PLAN_API_KEY_TYPE &&
    Boolean(item.apiKey?.trim())
  );
}

export async function ensureGloomCnTeamPlanProjectApiKey(params: {
  apiClient: ApiClient;
  authorization: string;
  host: string;
  teamContext: GloomCnTeamPlanBizContext;
  timeoutMs: number;
}): Promise<GloomCnTeamPlanApiKeySummary | null> {
  const result = await ensureGloomCnTeamPlanProjectApiKeyWithStatus(params);
  return result.apiKey;
}

export async function ensureGloomCnTeamPlanProjectApiKeyWithStatus(params: {
  apiClient: ApiClient;
  authorization: string;
  host: string;
  teamContext: GloomCnTeamPlanBizContext;
  timeoutMs: number;
}): Promise<GloomCnTeamPlanApiKeyEnsureResult> {
  const listUrl = buildGloomCnTeamPlanApiKeysUrl(params.host, params.teamContext);
  const listPayload = await readApiJson<GloomCnBizEnvelope<GloomCnTeamPlanApiKeySummary[]>>(
    params.apiClient,
    listUrl,
    {
      method: "GET",
      timeoutMs: params.timeoutMs,
      headers: createGloomCnBizHeaders(params.authorization, params.teamContext),
    },
  );
  const apiKeys = isSuccessfulGloomCnBizEnvelope(listPayload) ? (listPayload.data ?? []) : [];
  const listDiagnostics = {
    ...createGloomCnBizEnvelopeDiagnostics(listPayload),
    apiKeyCount: apiKeys.length,
    usableApiKeyCount: apiKeys.filter(isUsableGloomCnTeamPlanApiKey).length,
  };
  const existingApiKey = apiKeys.find(isUsableGloomCnTeamPlanApiKey) ?? null;
  if (existingApiKey) {
    return {
      apiKey: existingApiKey,
      diagnostics: { list: listDiagnostics },
      status: "existing",
    };
  }

  // 一个账号可能有多个 Team Plan 项目，每个项目都需要自己的 keyType=2
  // 项目级 API Key；只给当前选中团队创建会导致切换到其他团队后 runtime 无法投影。
  const createPayload = await readApiJson<GloomCnBizEnvelope<GloomCnTeamPlanApiKeySummary>>(
    params.apiClient,
    listUrl,
    {
      method: "POST",
      timeoutMs: params.timeoutMs,
      headers: createGloomCnBizHeaders(params.authorization, params.teamContext),
      body: JSON.stringify(createGloomCnTeamPlanApiKeyPayload()),
    },
  );
  const createData = isSuccessfulGloomCnBizEnvelope(createPayload)
    ? (createPayload.data ?? null)
    : null;
  const createdApiKey =
    createData && isUsableGloomCnTeamPlanApiKey(createData) ? createData : null;
  return {
    apiKey: createdApiKey,
    diagnostics: {
      create: {
        ...createGloomCnBizEnvelopeDiagnostics(createPayload),
        dataHasApiKey: Boolean(createPayload.data?.apiKey?.trim()),
        dataKeyType:
          typeof createPayload.data?.keyType === "number" ? createPayload.data.keyType : null,
        dataName: createPayload.data?.name?.trim() || null,
      },
      list: listDiagnostics,
    },
    status: createdApiKey ? "created" : "missing",
  };
}

function buildGloomCnTeamPlanApiKeysUrl(
  host: string,
  teamContext: GloomCnTeamPlanBizContext,
): string {
  return (
    `${host}/api/biz/v1/organization/${encodeURIComponent(teamContext.organizationId)}` +
    `/projects/${encodeURIComponent(teamContext.projectId)}/api_keys`
  );
}

function isSuccessfulGloomCnBizEnvelope(envelope: GloomCnBizEnvelope<unknown>): boolean {
  if (envelope.success === false) {
    return false;
  }
  if (typeof envelope.code === "number") {
    return envelope.code === 0 || envelope.code === 200;
  }
  return envelope.success === true || envelope.data !== undefined;
}

function createGloomCnBizEnvelopeDiagnostics(
  envelope: GloomCnBizEnvelope<unknown>,
): GloomCnBizEnvelopeDiagnostics {
  return {
    code: typeof envelope.code === "number" ? envelope.code : null,
    msg: envelope.msg?.trim() || null,
    success: typeof envelope.success === "boolean" ? envelope.success : null,
  };
}
