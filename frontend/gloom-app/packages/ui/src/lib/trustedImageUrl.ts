import { hasLocalPluginCatalog } from "@/lib/pluginStoreNavigation.js";

/** UI 远端图片只允许 HTTPS；失败时由各展示组件回退到本地图标。 */
export function isTrustedImageUrl(url: string | undefined): url is string {
  // Natsum 的插件商店只用随应用发布的图标，不向第三方图片 CDN 建立请求。
  if (hasLocalPluginCatalog) return false;
  return typeof url === "string" && url.startsWith("https://");
}
