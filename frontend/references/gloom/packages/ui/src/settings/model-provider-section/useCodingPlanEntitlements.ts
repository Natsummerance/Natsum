import { buildStartPlanEntitlementOptions } from "@/lib/startPlanEntitlementOptions.js";
import { useCallback, useEffect, useMemo, useRef } from "react";
import type { ProviderSettingsView } from "@gloom/services";
import {
  getModelProviderFamilySpec,
  type ModelProviderFamilySpec,
  type ProviderFamilyConnectionSelection,
  type ProviderFamilyConnectionSelectionSettings,
  type GloomAccountAccess,
  type GloomProviderAccountAccess,
} from "@gloom/shared";
import {
  useUsageEntitlement,
  type UsageEntitlementRefreshOptions,
} from "@/hooks/useUsageEntitlement.js";
import type { CodingPlanEntitlementState } from "@/settings/model-provider-section/constants.js";
import { buildUsageEntitlementCacheKey } from "@/lib/usageEntitlementCache.js";
import { resolveAccountProviderInspectionAccess } from "@/lib/accountProviderAccess.js";

export function resolveCodingPlanProviderFingerprintAutoRefresh({
  loading,
  providerFingerprint,
  skippedProviderFingerprint,
  suppressAutoRefresh,
}: {
  loading: boolean;
  providerFingerprint: string;
  skippedProviderFingerprint: string;
  suppressAutoRefresh: boolean;
}): {
  shouldRefresh: boolean;
  skippedProviderFingerprint: string;
} {
  if (loading || !providerFingerprint) {
    return { shouldRefresh: false, skippedProviderFingerprint };
  }
  if (suppressAutoRefresh) {
    return {
      shouldRefresh: false,
      skippedProviderFingerprint: providerFingerprint,
    };
  }
  if (skippedProviderFingerprint === providerFingerprint) {
    return {
      shouldRefresh: false,
      skippedProviderFingerprint: "",
    };
  }
  return { shouldRefresh: true, skippedProviderFingerprint: "" };
}

function useProviderFamilyEntitlements(params: {
  familySpec: ModelProviderFamilySpec;
  selection: ProviderFamilyConnectionSelection | undefined;
  providerSettingsView: ProviderSettingsView | null;
}) {
  const codingPlanProviderId =
    params.selection?.kind === "team-coding-plan"
      ? params.familySpec.teamCodingPlanProviderId
      : params.familySpec.individualCodingPlanProviderId;
  const startPlanProviderId = params.familySpec.startPlanProviderId;
  const accountAccess = resolveAccountProviderInspectionAccess(
    params.providerSettingsView,
    codingPlanProviderId,
  );
  const startOptions = buildStartPlanEntitlementOptions(
    params.providerSettingsView,
    startPlanProviderId,
  );
  const registryFingerprint = accountAccess
    ? JSON.stringify([params.providerSettingsView?.revision, accountAccess])
    : "";
  const startProviderFingerprint = startOptions.enabled ? (startOptions.cacheKey ?? "") : "";
  const entitlementAccess = resolveEntitlementAccountAccess(
    accountAccess?.access,
    params.selection,
  );
  // Team 查询身份还包含 product/org/project。只使用 Registry 静态 Access
  // 会让切换团队后复用上一项目的权益缓存，因此 cache identity 必须包含执行期账号上下文。
  const codingFingerprint = registryFingerprint
    ? JSON.stringify([registryFingerprint, entitlementAccess])
    : "";
  const codingEnabled = Boolean(codingFingerprint);
  const startEnabled = Boolean(startProviderFingerprint);
  const coding = useUsageEntitlement({
    enabled: codingEnabled,
    refreshOnMount: false,
    includeSubscription: true,
    preferredProviderId: codingPlanProviderId,
    accountAccess: entitlementAccess,
    allowDisabledPreferredProvider: true,
    requirePreferredProvider: true,
    allowEnvApiKey: false,
    cacheKey: buildUsageEntitlementCacheKey({
      providerId: codingPlanProviderId,
      providerFingerprint: codingFingerprint,
    }),
  });
  const start = useUsageEntitlement(startOptions);

  return useMemo(
    () => ({
      coding,
      codingEnabled,
      codingFingerprint,
      codingPlanProviderId,
      start,
      startEnabled,
      startPlanProviderId,
      startProviderFingerprint,
    }),
    // Family 编排重构后这里每次渲染都返回新对象，导致上层等价权益事实
    // 失去引用稳定性，并把套餐状态更新放大成 Provider 设置页的 access refresh 循环。
    [
      coding.error,
      coding.loading,
      coding.refresh,
      coding.snapshot,
      codingEnabled,
      codingFingerprint,
      codingPlanProviderId,
      start.error,
      start.loading,
      start.refresh,
      start.snapshot,
      startEnabled,
      startPlanProviderId,
      startProviderFingerprint,
    ],
  );
}

function resolveEntitlementAccountAccess(
  access: GloomProviderAccountAccess | undefined,
  selection: ProviderFamilyConnectionSelection | undefined,
): GloomProviderAccountAccess | GloomAccountAccess | undefined {
  if (access?.mode !== "team-coding-plan" || selection?.kind !== "team-coding-plan") {
    // 展示查询针对这个套餐自身，不让执行期的 current 解析器改成当前另一套餐。
    return access && (access.mode === "start-plan" || access.mode === "individual-coding-plan")
      ? { type: "gloom-account", family: access.accountType, planKind: access.mode }
      : access;
  }
  return {
    type: "gloom-account",
    family: access.accountType,
    planKind: "team-coding-plan",
    productId: selection.productId,
    organizationId: selection.organizationId,
    projectId: selection.projectId,
  };
}

export function useCodingPlanAccessRefresh({
  refresh,
  selectedPlanKey,
}: {
  refresh: (options?: UsageEntitlementRefreshOptions) => Promise<void>;
  selectedPlanKey: string | null;
}): void {
  useEffect(() => {
    if (!selectedPlanKey) {
      return;
    }
    // 原 effect 依赖整个 selectedNavItem，额度和 loading 的投影变化也会
    // 被误判为用户重新打开套餐。这里只响应稳定的套餐选择身份。
    void refresh({ silent: true, reason: "access" });
  }, [refresh, selectedPlanKey]);
}

export function useCodingPlanEntitlements({
  providerSettingsView,
  connectionSelections = {},
  suppressProviderFingerprintAutoRefresh = false,
}: {
  providerSettingsView: ProviderSettingsView | null;
  connectionSelections?: ProviderFamilyConnectionSelectionSettings;
  suppressProviderFingerprintAutoRefresh?: boolean;
}): {
  entitlements: Partial<Record<string, CodingPlanEntitlementState>>;
  /** 当前具备 Account Access、能够独立查询权益的 Start Plan Provider。 */
  enabledStartPlanProviderIds: string[];
  refresh: (options?: UsageEntitlementRefreshOptions) => Promise<void>;
} {
  const skippedProviderFingerprintAutoRefreshRef = useRef("");
  const loading = providerSettingsView === null;
  // React Hook 必须保持固定调用顺序，因此显式调用两个 Family，而不是动态遍历 Spec。
  const gloomFamily = useProviderFamilyEntitlements({
    familySpec: getModelProviderFamilySpec("gloom"),
    selection: connectionSelections.gloom,
    providerSettingsView,
  });
  const gloomcnFamily = useProviderFamilyEntitlements({
    familySpec: getModelProviderFamilySpec("gloomcn"),
    selection: connectionSelections.gloomcn,
    providerSettingsView,
  });

  const refresh = useCallback(
    (options: UsageEntitlementRefreshOptions = {}) => {
      // Start/Coding 使用独立 provider id 与 cache key；两边都可用时并行刷新。
      const refreshJobs: Array<Promise<void>> = [];
      if (gloomFamily.codingEnabled) {
        refreshJobs.push(gloomFamily.coding.refresh(options));
      }
      if (gloomFamily.startEnabled) {
        refreshJobs.push(gloomFamily.start.refresh(options));
      }
      if (gloomcnFamily.codingEnabled) {
        refreshJobs.push(gloomcnFamily.coding.refresh(options));
      }
      if (gloomcnFamily.startEnabled) {
        refreshJobs.push(gloomcnFamily.start.refresh(options));
      }
      return Promise.all(refreshJobs).then(() => undefined);
    },
    [
      gloomcnFamily.coding.refresh,
      gloomcnFamily.codingEnabled,
      gloomcnFamily.start.refresh,
      gloomcnFamily.startEnabled,
      gloomFamily.coding.refresh,
      gloomFamily.codingEnabled,
      gloomFamily.start.refresh,
      gloomFamily.startEnabled,
    ],
  );

  const providerFingerprint = useMemo(
    () =>
      [
        gloomFamily.codingFingerprint,
        gloomFamily.startEnabled ? gloomFamily.startProviderFingerprint : "",
        gloomcnFamily.codingFingerprint,
        gloomcnFamily.startEnabled ? gloomcnFamily.startProviderFingerprint : "",
      ]
        .filter(Boolean)
        .join("|"),
    [
      gloomcnFamily.codingFingerprint,
      gloomcnFamily.startEnabled,
      gloomcnFamily.startProviderFingerprint,
      gloomFamily.codingFingerprint,
      gloomFamily.startEnabled,
      gloomFamily.startProviderFingerprint,
    ],
  );

  useEffect(() => {
    const decision = resolveCodingPlanProviderFingerprintAutoRefresh({
      loading,
      providerFingerprint,
      skippedProviderFingerprint: skippedProviderFingerprintAutoRefreshRef.current,
      suppressAutoRefresh: suppressProviderFingerprintAutoRefresh,
    });
    skippedProviderFingerprintAutoRefreshRef.current = decision.skippedProviderFingerprint;
    if (!decision.shouldRefresh) {
      return;
    }

    // provider 配置异步加载或保存后，首次 entitlement 快照可能还是旧的。
    // 连接方式同步会单独刷新 Account Access，不能把同一次变化再扩散成套餐/余额刷新。
    refresh({ force: true, silent: true, reason: "auth" });
  }, [providerFingerprint, loading, refresh, suppressProviderFingerprintAutoRefresh]);

  return useMemo(
    () => ({
      entitlements: {
        [gloomFamily.codingPlanProviderId]: {
          snapshot: gloomFamily.coding.snapshot,
          loading: gloomFamily.coding.loading,
          error: gloomFamily.coding.error,
        },
        [gloomFamily.startPlanProviderId]: {
          snapshot: gloomFamily.startEnabled ? gloomFamily.start.snapshot : null,
          loading: gloomFamily.startEnabled ? gloomFamily.start.loading : false,
          error: gloomFamily.startEnabled ? gloomFamily.start.error : null,
        },
        [gloomcnFamily.codingPlanProviderId]: {
          snapshot: gloomcnFamily.coding.snapshot,
          loading: gloomcnFamily.coding.loading,
          error: gloomcnFamily.coding.error,
        },
        [gloomcnFamily.startPlanProviderId]: {
          snapshot: gloomcnFamily.startEnabled ? gloomcnFamily.start.snapshot : null,
          loading: gloomcnFamily.startEnabled ? gloomcnFamily.start.loading : false,
          error: gloomcnFamily.startEnabled ? gloomcnFamily.start.error : null,
        },
      },
      enabledStartPlanProviderIds: [
        ...(gloomFamily.startEnabled ? [gloomFamily.startPlanProviderId] : []),
        ...(gloomcnFamily.startEnabled ? [gloomcnFamily.startPlanProviderId] : []),
      ],
      refresh,
    }),
    [gloomcnFamily, refresh, gloomFamily],
  );
}
