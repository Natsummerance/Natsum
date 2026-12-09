import {
  gloomProtocolMethods,
  gloomPluginsReferenceCatalogResultSchema,
  type GloomPluginsReferenceCatalogParams,
} from "@gloom/shared";
import type { GloomProtocolClient } from "#src/gloom-agent/gloomProtocolClient.js";

/** 旧协议严格校验响应；新展示字段走独立入口，只有 -32601 能证明旧 Agent 不支持。 */
export async function requestPluginReferenceCatalog(
  client: Pick<GloomProtocolClient, "request">,
  params: GloomPluginsReferenceCatalogParams,
) {
  try {
    return await client.request(
      gloomProtocolMethods.pluginsReferenceCatalogWithCategory,
      params,
      gloomPluginsReferenceCatalogResultSchema,
    );
  } catch (error) {
    if (!(typeof error === "object" && error !== null && "code" in error && error.code === -32601))
      throw error;
    return client.request(
      gloomProtocolMethods.pluginsReferenceCatalog,
      params,
      gloomPluginsReferenceCatalogResultSchema,
    );
  }
}
