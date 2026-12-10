import {
  normalizeAgentProviderToGloomAgent,
  GLOOM_AGENT_PROVIDER,
  type GloomProvider,
} from "@gloom/shared";
import { GLOOM_AGENT_PROVIDERS } from "./gloomProviders.js";

interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export const LAST_SELECTED_AGENT_PROVIDER_STORAGE_KEY = "gloom-last-agent-provider";

function getBrowserStorage(): StorageLike | null {
  if (typeof window === "undefined") {
    return null;
  }

  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function isAgentProvider(value: unknown): value is GloomProvider {
  return typeof value === "string" && GLOOM_AGENT_PROVIDERS.includes(value as GloomProvider);
}

export function readLastSelectedAgentProvider(storage: StorageLike | null = getBrowserStorage()): GloomProvider | null {
  const rawValue = storage?.getItem(LAST_SELECTED_AGENT_PROVIDER_STORAGE_KEY);
  if (!isAgentProvider(rawValue)) {
    return GLOOM_AGENT_PROVIDER;
  }

  // Bugfix: 单 Gloom Agent 迁移后，旧本地存储里已移除的第三方 provider 值不能再参与首屏预热。
  // 否则 UI 会短暂以旧 provider 作为事实源发起 prepare/create，和 agent server 的 gloom 状态产生竞态。
  return normalizeAgentProviderToGloomAgent(rawValue);
}

export function persistLastSelectedAgentProvider(
  provider: GloomProvider,
  storage: StorageLike | null = getBrowserStorage(),
) {
  // Bugfix: 迁移到单 Gloom Agent 后，旧本地存储里可能还保存已移除的第三方 provider。
  // 如果继续照读，草稿预热和首发 createTask 会在 UI 层短暂走错 provider。这里统一收敛到 gloom。
  storage?.setItem(
    LAST_SELECTED_AGENT_PROVIDER_STORAGE_KEY,
    normalizeAgentProviderToGloomAgent(provider),
  );
}
