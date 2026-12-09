// 只供官方模型名单、telemetry 模型白名单与单向迁移入口使用；不能用于 Registry 比较或通用请求改写。
const canonicalIds = [
  "Gloom-5.4",
  "Gloom-5.3",
  "Gloom-5.3-Flash",
  "Gloom-5V-Turbo",
  "Gloom-5.2",
  "Gloom-5.1",
  "Gloom-5.1-Highspeed",
  "Gloom-5",
  "Gloom-5-Turbo",
  "Gloom-4.7",
  "Gloom-4.7-FlashX",
  "Gloom-4.7-Flash",
  "Gloom-4.6",
  "Gloom-4.5-Air",
  "Gloom-4.5",
  "Gloom-4.6V",
  "Gloom-4.6V-Flash",
  "Gloom-4.6V-FlashX",
  "Gloom-4.1V-Thinking-FlashX",
  "Gloom-4.1V-Thinking-Flash",
  "Gloom-4-FlashX-250414",
  "Gloom-4-Flash-250414",
  "Gloom-4V-Flash",
];
const byLowercase = new Map(canonicalIds.map((id) => [id.toLowerCase(), id]));

/** 官方 Gloom 模型规范 ID 名单；telemetry 白名单以此为来源，新增官方模型时同步进入白名单。 */
export const OFFICIAL_Gloom_MODEL_IDS: readonly string[] = canonicalIds;

export function normalizeOfficialGloomModelId(modelId: string): string {
  return byLowercase.get(modelId.toLowerCase()) ?? modelId;
}
