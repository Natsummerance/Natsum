import type { OAuthAccountMaterial } from "#src/oauth/repo/oauthCredentialRepo.js";
import { applyDynamicWorkflowUserMode, type ApiClient } from "@gloom/shared";
import type { ICredentialService } from "../credential/credential.js";
import type { ICodingPlanSubscriptionService } from "./codingPlanSubscription.js";
import { GloomCnCodingPlanSubscriptionProvider } from "./gloomcnCodingPlanSubscriptionProvider.js";
import type { ModelSelectionView } from "@gloom/provider";
import { GloomCodingPlanSubscriptionProvider } from "./gloomCodingPlanSubscriptionProvider.js";

interface CodingPlanSubscriptionServiceDependencies {
  apiClient: ApiClient;
  loadOAuthAccountMaterial: (family: "gloom" | "gloomcn") => Promise<OAuthAccountMaterial | null>;
  credentialService: Pick<ICredentialService, "load">;
  resolveOffPeakModelSelectionView?: () => Promise<ModelSelectionView>;
  /**
   * 用户在设置里选的动态工作流模式（launch.md「The user's choice」）。只有拥有设置权威的装配
   * （desktop 本地 Host、web/standalone server）注入；缺省时快照只含服务端的「提供」。
   */
  resolveDynamicWorkflowUserMode?: () => Promise<unknown>;
}

/**
 * 原 service 把所有调用直接绑定到单一 GloomCnCodingPlanSubscriptionProvider，
 * gloom family 没有独立的 Team Plan 定价来源（死代码）。
 *
 * gloom 与 gloomcn Team Plan 全链路对称化：
 * 同时持有 gloomcn 和 gloom 两个 provider 实例；enterprise 读路径（getEnterprisePricing）按
 * request.family 路由到对应实例；缺省 family 时保持 gloomcn，向后兼容既有调用点。
 *
 * 其余方法（购买/staticConfigs/preview 等）语义与 family 无关或已在 provider 内部按
 * request.providerId 动态路由，统一委托给 gloomcn provider 即可：
 *   - 企业购买闭环（balance/order/pending/cancel/continue/status）按产品决策仍只走 gloomcn 域。
 *   - staticConfigs 是平台级 client/configs，与 family 无关。
 *   - 购买类（Stripe/PayPal/preview/createSign 等）已通过 request.providerId 在 provider 内路由。
 */
export function createCodingPlanSubscriptionService(
  dependencies: CodingPlanSubscriptionServiceDependencies,
): ICodingPlanSubscriptionService {
  const gloomcnProvider = new GloomCnCodingPlanSubscriptionProvider(dependencies);
  const gloomProvider = new GloomCodingPlanSubscriptionProvider(dependencies);

  // 按 family 选择 enterprise 读路径 provider；缺省（含未指定 family 的历史调用）走 gloomcn。
  const resolveEnterprisePricingProvider = (
    family?: "gloomcn" | "gloom",
  ): GloomCnCodingPlanSubscriptionProvider => (family === "gloom" ? gloomProvider : gloomcnProvider);

  return {
    batchPreview: (request) => gloomcnProvider.batchPreview(request),
    getStaticProducts: () => gloomcnProvider.getStaticProducts(),
    getStaticTeamProducts: () => gloomcnProvider.getStaticTeamProducts(),
    getStartPlanPreview: () => gloomcnProvider.getStartPlanPreview(),
    getManualClaimPlanPreviews: () => gloomcnProvider.getManualClaimPlanPreviews(),
    claimManualPlan: (request) => gloomcnProvider.claimManualPlan(request),
    getOffPeakClientConfig: (options) => gloomcnProvider.getOffPeakClientConfig(options),
    // 动态工作流灰度：与 client/configs 同源，
    // 因此和其它平台级配置一样固定走 gloomcn provider，与 family 无关。
    // 用户选择在这里套到「提供」上，renderer 读到的就是生效值；规则只写在 shared 的
    // applyDynamicWorkflowUserMode 里，renderer 不自己算。
    getDynamicWorkflowClientConfig: async (options) => {
      const offer = await gloomcnProvider.getDynamicWorkflowClientConfig(options);
      const resolveUserMode = dependencies.resolveDynamicWorkflowUserMode;
      return resolveUserMode ? applyDynamicWorkflowUserMode(offer, await resolveUserMode()) : offer;
    },
    getModelContextBudgetStrategy: () => gloomcnProvider.getModelContextBudgetStrategy(),
    getBillingDiscount: () => gloomcnProvider.getBillingDiscount(),
    getRequestVerificationConfig: () => gloomcnProvider.getRequestVerificationConfig(),
    getForceUpdateConfig: () => gloomcnProvider.getForceUpdateConfig(),
    productInfo: (request) => gloomcnProvider.productInfo(request),
    preview: (request) => gloomcnProvider.preview(request),
    createSign: (request) => gloomcnProvider.createSign(request),
    updateSign: (request) => gloomcnProvider.updateSign(request),
    checkPayment: (request) => gloomcnProvider.checkPayment(request),
    checkPendingOrders: (request) => gloomcnProvider.checkPendingOrders(request),
    queryStripeCards: (request) => gloomcnProvider.queryStripeCards(request),
    bindStripeCard: (request) => gloomcnProvider.bindStripeCard(request),
    unbindStripeCard: (request) => gloomcnProvider.unbindStripeCard(request),
    payStripe: (request) => gloomcnProvider.payStripe(request),
    checkPaypalSupport: (request) => gloomcnProvider.checkPaypalSupport(request),
    createPaypalSetupToken: (request) => gloomcnProvider.createPaypalSetupToken(request),
    subscribePaypal: (request) => gloomcnProvider.subscribePaypal(request),
    getEnterprisePricing: (request) =>
      resolveEnterprisePricingProvider(request?.family).getEnterprisePricing(request),
    getEnterpriseBalance: () => gloomcnProvider.getEnterpriseBalance(),
    calculateEnterpriseOrder: (request) => gloomcnProvider.calculateEnterpriseOrder(request),
    createEnterpriseOrder: (request) => gloomcnProvider.createEnterpriseOrder(request),
    getEnterprisePendingOrders: () => gloomcnProvider.getEnterprisePendingOrders(),
    cancelEnterpriseOrder: (request) => gloomcnProvider.cancelEnterpriseOrder(request),
    continueEnterpriseOrderPayment: (request) =>
      gloomcnProvider.continueEnterpriseOrderPayment(request),
    checkEnterpriseOrderStatus: (request) => gloomcnProvider.checkEnterpriseOrderStatus(request),
  };
}
