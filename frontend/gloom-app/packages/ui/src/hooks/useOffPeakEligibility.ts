import { useEffect } from "react";
import type { AppSettings } from "@gloom/shared";
import { useServices } from "@/hooks/useServices.js";
import { useOffPeakTaskStore } from "@/store/offPeakTaskStore.js";

/** 两个闲时入口共享初始化/连接/Registry 通知边界，不在组件中另存资格。 */
export function useOffPeakEligibility(
  settings: AppSettings | null | undefined,
  registryRevision: number | undefined,
): void {
  const { offPeakTaskService, codingPlanSubscriptionService, modelSelectionService } = useServices();
  const initialize = useOffPeakTaskStore((state) => state.initialize);
  const refresh = useOffPeakTaskStore((state) => state.refreshCodingPlanSupport);
  const family = settings?.providerFamilyDomain;
  const connection = family ? settings?.providerFamilyConnectionSelections?.[family] : undefined;
  const freshnessKey = settings
    ? JSON.stringify([registryRevision, family, connection])
    : undefined;

  useEffect(() => {
    void initialize({ offPeakTaskService, codingPlanSubscriptionService });
    if (!("natsumModelBridge" in modelSelectionService)) return;
    let lastCatalog: string | undefined;
    const subscription = modelSelectionService.onDidChange(({ providers, preferredSelection }) => {
      const catalog = JSON.stringify([providers, preferredSelection]);
      if (catalog === lastCatalog) return;
      lastCatalog = catalog;
      void initialize({ offPeakTaskService, codingPlanSubscriptionService });
    });
    return () => subscription.dispose();
  }, [initialize, offPeakTaskService, codingPlanSubscriptionService, modelSelectionService]);

  useEffect(() => {
    if (freshnessKey === undefined) return;
    // Settings 变化只是失效信号；ProviderSettings View revision 来自 Registry 已完成发布。
    // 即使选择没变，账号稍后就绪也会重查；相同 key 的双入口通知由 Store 去重。
    void refresh(offPeakTaskService, freshnessKey);
  }, [freshnessKey, offPeakTaskService, refresh]);
}
