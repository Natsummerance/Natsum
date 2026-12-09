import {
  BUILTIN_MODEL_PROVIDER_IDS,
  BUILTIN_PROVIDER_TEMPLATE_IDS,
} from "./model-provider-types.js";
import { normalizeOfficialGloomModelId } from "./official-gloom-model-id.js";

// 不凭用户自定义 Provider 的名字猜所属站点；闲时 Ticket 的绑定身份也不能改。
export function migrateLegacyOfficialGloomModelId(providerId: string, modelId: string): string {
  return /^(?:builtin:(?:gloom|gloomcn)(?:-start-plan|-coding-plan)?|account:(?:gloom|gloomcn)-(?:start-plan|individual-coding-plan|team-coding-plan))$/.test(
    providerId,
  )
    ? normalizeOfficialGloomModelId(modelId)
    : modelId;
}

/**
 * 仅供已发布旧数据的单向升级使用，不是运行时 Provider 别名或选择兜底。
 * 依赖当前账号解释旧 Coding Plan 会使离线/SSH 迁移丢失原意图。
 * 同域 Individual 仅是确定性迁移落点，当前账号对应留给有效选择解析，不能据此绑定执行。
 * 迁移不查模型/档位是否可用；普通未知 ID 不构成旧格式证据。
 */
export function migrateLegacyModelProviderId(providerId: string): string | undefined {
  switch (providerId) {
    case "builtin:gloomcn":
      return BUILTIN_PROVIDER_TEMPLATE_IDS.gloomcn;
    case "builtin:gloom":
      return BUILTIN_PROVIDER_TEMPLATE_IDS.gloom;
    case "builtin:gloomcn-start-plan":
      return BUILTIN_MODEL_PROVIDER_IDS.gloomcnStartPlan;
    case "builtin:gloom-start-plan":
      return BUILTIN_MODEL_PROVIDER_IDS.gloomStartPlan;
    case "builtin:gloomcn-coding-plan":
      return BUILTIN_MODEL_PROVIDER_IDS.gloomcnIndividualCodingPlan;
    case "builtin:gloom-coding-plan":
      return BUILTIN_MODEL_PROVIDER_IDS.gloomIndividualCodingPlan;
    default:
      return providerId.startsWith("builtin:") ? undefined : providerId;
  }
}
