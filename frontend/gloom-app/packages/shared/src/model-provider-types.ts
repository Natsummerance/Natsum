/* eslint-disable max-lines -- 模型供应商 schema、迁移和运行时投影 helper 需要共享同一套类型边界，暂时集中在单文件避免契约分散。 */
export const BUILTIN_PROVIDER_TEMPLATE_IDS = {
  gloom: "gloom-api",
  gloomcn: "gloomcn-api",
} as const;

/**
 * Gloom / GloomCn 官方模板（含 Coding Plan 与标准 API）；顺序即模板选择页的展示顺序。
 * 用户由这些模板创建的 Provider 视为官方来源，供草稿模型迁移判定。
 */
export const OFFICIAL_PROVIDER_TEMPLATE_IDS: readonly string[] = [
  BUILTIN_PROVIDER_TEMPLATE_IDS.gloomcn,
  BUILTIN_PROVIDER_TEMPLATE_IDS.gloom,
  "gloomcn-standard-api",
  "gloom-standard-api",
];

export const BUILTIN_MODEL_PROVIDER_IDS = {
  gloomIndividualCodingPlan: "account:gloom-individual-coding-plan",
  gloomTeamCodingPlan: "account:gloom-team-coding-plan",
  gloomStartPlan: "account:gloom-start-plan",
  gloomcnIndividualCodingPlan: "account:gloomcn-individual-coding-plan",
  gloomcnTeamCodingPlan: "account:gloomcn-team-coding-plan",
  gloomcnStartPlan: "account:gloomcn-start-plan",
} as const;

export type BuiltinOAuthProviderId = keyof typeof BUILTIN_MODEL_PROVIDER_IDS;

export type BuiltinModelProviderId = (typeof BUILTIN_MODEL_PROVIDER_IDS)[BuiltinOAuthProviderId];

export function isBuiltinModelProviderId(id: string): id is BuiltinModelProviderId {
  return (
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomIndividualCodingPlan ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomTeamCodingPlan ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomStartPlan ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomcnIndividualCodingPlan ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomcnTeamCodingPlan ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomcnStartPlan
  );
}

export function isGloomCodingPlanProviderId(id: string): boolean {
  return (
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomIndividualCodingPlan ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomTeamCodingPlan ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomStartPlan
  );
}

export function isGloomCnStartPlanProviderId(id: string): boolean {
  return id === BUILTIN_MODEL_PROVIDER_IDS.gloomcnStartPlan;
}

export function isStartPlanModelProviderId(id: string): boolean {
  return (
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomStartPlan ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomcnStartPlan
  );
}

/**
 * 个人版 Coding Plan（不含 Start Plan 与 Team Plan）。
 * Start Plan 用 disconnected 展示领取/付费卡，Team Plan 有独立文案，
 * "服务端明确无权益"只对个人版需要区分成"未开通"。
 */
export function isIndividualCodingPlanModelProviderId(id: string): boolean {
  return (
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomIndividualCodingPlan ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomcnIndividualCodingPlan
  );
}

export function isCodingPlanModelProviderId(id: string): boolean {
  return (
    isGloomCodingPlanProviderId(id) ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomcnIndividualCodingPlan ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomcnTeamCodingPlan ||
    id === BUILTIN_MODEL_PROVIDER_IDS.gloomcnStartPlan
  );
}

/** 一个正式 Model 的连通性测试结果。 */
export type ModelConnectivityResult =
  | { readonly success: true }
  | {
      readonly success: false;
      readonly error: {
        readonly message: string;
        /** 设置连接测试边界已确认的资格失败；其他执行错误保留原消息。 */
        readonly code?: "provider-unavailable" | "model-unavailable";
      };
    };
