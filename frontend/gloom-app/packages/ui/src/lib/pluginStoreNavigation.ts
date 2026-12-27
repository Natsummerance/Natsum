import { isPublicStoreMarketplaceId as isGloomPublicMarket } from "@gloom/shared";

const OPEN_PLUGIN_STORE_EVENT = "gloom:open-plugin-store";

// Natsum 使用 ZCode 原版目录。仅将 UI 内写死的内置入口指向该目录，服务端返回的
// 插件 ID 应原样用于安装、启用及权限判断，不能按裸名称匹配第三方市场。
export const hasLocalPluginCatalog = typeof import.meta.env?.VITE_NATSUM_FILES_ENABLED === "boolean";
const LOCAL_MARKETPLACE_ID = "zcode-plugins-official";

export function isPublicStoreMarketplaceId(id: string): boolean {
  return isGloomPublicMarket(id) || (hasLocalPluginCatalog && id === LOCAL_MARKETPLACE_ID);
}

export function builtinPluginId(id: string): string {
  if (!hasLocalPluginCatalog || !id.endsWith("@gloom-plugins-official")) return id;
  return id.replace(/^gloom-(guide|site)@/, "zcode-$1@").replace(/@gloom-plugins-official$/, "@" + LOCAL_MARKETPLACE_ID);
}

export interface PluginStoreOpenTarget {
  pluginId?: string;
  intent?: "add-marketplace";
  returnScopeKey?: string;
}

let pendingTarget: PluginStoreOpenTarget | null = null;

/** 统一承载 Store 入口的目标插件与 Settings 返回位置。Marketplace 只允许返回 User 视图。 */
export function requestPluginStoreOpen(value?: string | PluginStoreOpenTarget): void {
  const normalized = typeof value === "string" ? value.trim() : undefined;
  pendingTarget =
    typeof value === "object"
      ? { ...value, ...(value.returnScopeKey ? { returnScopeKey: "user" } : {}) }
      : normalized
        ? normalized.includes("@")
          ? { pluginId: normalized }
          : { returnScopeKey: "user" }
        : {};
  if (typeof window === "undefined") return;
  window.dispatchEvent(
    new CustomEvent<PluginStoreOpenTarget>(OPEN_PLUGIN_STORE_EVENT, {
      detail: pendingTarget,
    }),
  );
}

export function consumePluginStoreOpenTarget(): PluginStoreOpenTarget | null {
  const target = pendingTarget;
  pendingTarget = null;
  return target;
}

export function addPluginStoreOpenListener(
  listener: (target: PluginStoreOpenTarget) => void,
): () => void {
  if (typeof window === "undefined") return () => {};
  const handleOpen = (event: Event) => {
    listener((event as CustomEvent<PluginStoreOpenTarget>).detail ?? {});
  };
  window.addEventListener(OPEN_PLUGIN_STORE_EVENT, handleOpen);
  return () => window.removeEventListener(OPEN_PLUGIN_STORE_EVENT, handleOpen);
}
