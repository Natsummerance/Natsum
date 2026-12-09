import { BUILTIN_MODEL_PROVIDER_IDS, resolveGloomBusinessBaseUrl } from "@gloom/shared";
import type { CodingPlanSubscriptionProviderId } from "@gloom/shared";
import {
  GloomCnCodingPlanSubscriptionProvider,
  createGloomLoginAuthHeaders,
} from "./gloomcnCodingPlanSubscriptionProvider.js";

/**
 * GloomCodingPlanSubscriptionProvider
 *
 * 历史上 Team Plan 企业定价只在 gloomcn family 上落地，service 层把所有
 * enterprise 读请求直接打到 GloomCnCodingPlanSubscriptionProvider，硬编码 gloomcn
 * 域名 + gloomcnCodingPlan providerId + gloomcn OAuth token。gloom family 即使生成
 * 了 team plan 连接键，也无独立的定价数据来源（死代码）。
 *
 * gloom 与 gloomcn Team Plan 全链路对称化：
 * 本类继承 GloomCnCodingPlanSubscriptionProvider，仅覆盖 enterprise 读路径的 family 维度：
 *   - providerId  → gloomCodingPlan
 *   - 业务域名   → resolveGloomCodingPlanHost()（测试 配置的 GLOOM Business origin / 线上 api.gloom.ai）
 *   - OAuth token → 同一会话的套餐材料（复用父类）
 *   - 鉴权头     → createGloomLoginAuthHeaders()
 *
 * 覆盖范围：仅 getEnterprisePricing + enrichEnterprisePricingTeamProjects 相关的
 * family 维度（通过 protected 虚方法）。企业购买闭环（balance/order/pending/cancel/
 * continue/status）仍由父类走 gloomcn 域，符合 gloom Team Plan "仅读定价+团队上下文" 的产品边界。
 *
 * 其余方法（batchPreview/preview/productInfo/checkPayment/checkPendingOrders/
 * Stripe/PayPal/createSign/updateSign/staticConfigs）全部复用父类：
 *   - 购买类已通过 request.providerId 在父类 resolveEndpointConfig 内动态路由
 *     （gloom 走 /api/pay + gloom host + gloom token，gloomcn 走 /api/biz + gloomcn host + gloomcn token）。
 *   - staticConfigs 是平台级 client/configs，与 family 无关。
 */
export class GloomCodingPlanSubscriptionProvider extends GloomCnCodingPlanSubscriptionProvider {
  protected codingPlanProviderId(): CodingPlanSubscriptionProviderId {
    return BUILTIN_MODEL_PROVIDER_IDS.gloomIndividualCodingPlan;
  }

  protected resolveFamilyEnterpriseHost(): string {
    return resolveGloomCodingPlanHost();
  }

  protected createFamilyEnterpriseAuthHeaders(token: string): Record<string, string> {
    return createGloomLoginAuthHeaders(token);
  }
}

/**
 * gloom 业务域名（/api/biz 与 /api/pay）。
 * 与父类 file-scoped 的 resolveGloomCodingPlanHost 等价；这里独立保留是因为父类该函数未 export。
 * 必须与父类实现保持一致：跟随产品环境（测试 配置的 GLOOM Business origin / 线上 api.gloom.ai）。
 */
function resolveGloomCodingPlanHost(): string {
  return resolveGloomBusinessBaseUrl(process.env);
}
