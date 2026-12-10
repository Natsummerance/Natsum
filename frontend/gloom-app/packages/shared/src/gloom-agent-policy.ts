import { z } from "zod";
import type { CommandAgentSource } from "./command-types.js";
import type { GloomProvider } from "./gloom-task-types-core.js";

export const GLOOM_AGENT_PROVIDER = "gloom" satisfies GloomProvider;
export const GLOOM_AGENT_PROVIDER_LABEL = "Natsum Agent";
export const GLOOM_COMMAND_AGENT_SOURCE = "gloomAgent" satisfies CommandAgentSource;

/**
 * 解析持久化/relay 数据时的 provider 归一 schema：
 * 已移除的第三方 provider 历史值仅作为归一化输入保留，统一收敛为 gloom；
 * 其它非法值保持拒绝，与收窄前的校验边界一致。
 */
export const legacyGloomProviderSchema = z
  .enum(["claude", "opencode", "gemini", "codex", "gloom"])
  .transform((): typeof GLOOM_AGENT_PROVIDER => GLOOM_AGENT_PROVIDER);

export const GLOOM_ENABLED_AGENT_PROVIDERS = [
  GLOOM_AGENT_PROVIDER,
] as const satisfies readonly GloomProvider[];

export const GLOOM_COMMAND_AGENT_SOURCES = [
  GLOOM_COMMAND_AGENT_SOURCE,
] as const satisfies readonly CommandAgentSource[];

export function normalizeAgentProviderToGloomAgent(
  _provider?: GloomProvider | null,
): GloomProvider {
  return GLOOM_AGENT_PROVIDER;
}

export function normalizeAgentProvidersToGloomAgent(
  _providers?: ReadonlyArray<GloomProvider> | null,
): GloomProvider[] {
  return [...GLOOM_ENABLED_AGENT_PROVIDERS];
}

export function normalizeCommandAgentSourceToGloomAgent(
  _agentSource?: CommandAgentSource | null,
): CommandAgentSource {
  return GLOOM_COMMAND_AGENT_SOURCE;
}

export function isGloomAgentProvider(
  provider: GloomProvider | null | undefined,
): provider is typeof GLOOM_AGENT_PROVIDER {
  return provider === GLOOM_AGENT_PROVIDER;
}
