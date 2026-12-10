import {
  GLOOM_AGENT_PROVIDER,
  GLOOM_AGENT_PROVIDER_LABEL,
  type GloomProvider,
} from "@gloom/shared";

export const GLOOM_AGENT_PROVIDERS: GloomProvider[] = [GLOOM_AGENT_PROVIDER];

export const GLOOM_AGENT_PROVIDER_LABELS: Record<GloomProvider, string> = {
  gloom: GLOOM_AGENT_PROVIDER_LABEL,
};

export function supportsGloomSessionFork(provider: GloomProvider): boolean {
  void provider;
  // 功能开关：fork 入口恢复对所有 Gloom provider 开放；实际可操作性仍由 task 状态、
  // assistant 目标和运行中保护 guard 控制，避免把 active/failed 分支暴露为可 fork。
  return true;
}

export function shouldHideGloomSessionForkAction(provider: GloomProvider): boolean {
  return !supportsGloomSessionFork(provider);
}
