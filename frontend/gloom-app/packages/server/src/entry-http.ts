import {
  createServerHostServices,
  createTopicResourcePeers,
  getAppConfigDir,
} from "@gloom/services/node";
import {
  materializeBundledGloomBuiltinProviderConfig,
  readBundledGloomBuiltinProviderConfig,
} from "./bundledGloomBuiltinProviderConfig.js";
import { createHttpServer, resolveHttpServerId } from "./http.js";

async function main(): Promise<void> {
  const gloomBuiltinProviderConfigFilePath = await materializeBundledGloomBuiltinProviderConfig({
    environmentConfigRoot: getAppConfigDir(),
    content: readBundledGloomBuiltinProviderConfig(),
  });
  const port = Number(process.env["PORT"]) || 3030;
  const host = process.env["GLOOM_SERVER_HOST"]?.trim() || process.env["HOST"]?.trim() || undefined;
  const staticRoot = process.env["GLOOM_WEB_STATIC_ROOT"]?.trim() || undefined;
  const authToken = process.env["GLOOM_SERVER_AUTH_TOKEN"]?.trim() || undefined;
  const topicResourcePeers = createTopicResourcePeers();
  const serverId = resolveHttpServerId();
  const { services, workspaceIdentityMapper, migrationFailedPathCount } =
    await createServerHostServices({
      topicResourceRelayChannel: (request) => topicResourcePeers.getChannel(request),
      sourceServerId: serverId,
      gloomBuiltinProviderConfigFilePath,
      providerProvisioningTargetEnabled: Boolean(authToken),
    });

  createHttpServer(services, port, {
    serverId,
    workspaceIdentityMapper,
    migrationFailedPathCount,
    virtualProjects: true,
    topicResourcePeers,
    ...(host ? { host } : {}),
    ...(staticRoot ? { staticRoot, spaFallback: true } : {}),
    ...(authToken ? { authToken, authRequired: true } : {}),
  });
}

void main().catch((error: unknown) => {
  console.error("[gloom-server:http] startup failed", error);
  process.exitCode = 1;
});
