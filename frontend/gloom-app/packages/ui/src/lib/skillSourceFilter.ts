import type { GloomProvider } from "@gloom/shared";

type SkillSourceType = "gloom" | "unknown";

export function resolveSkillSourceType(skillPath: string): SkillSourceType {
  const normalized = skillPath.replaceAll("\\", "/").toLowerCase();
  if (normalized.includes("/.gloom/skills/")) {
    return "gloom";
  }
  if (normalized.includes("/.gloom/cli/plugins/cache/")) {
    return "gloom";
  }
  return "unknown";
}

const SKILL_ID_PROVIDER_RE = /^gloom:/;

function isGloomSkill(skill: { id?: string; path: string; scope?: string }): boolean {
  return (
    // plugin skill 的真实路径在 CLI plugin cache 下，不在 `.gloom/skills`。
    // 服务层已用 scope 标记来源，前端过滤时要放行，否则 `/` 和 `$` 面板会漏掉插件技能。
    skill.scope === "plugin" ||
    (typeof skill.id === "string" && SKILL_ID_PROVIDER_RE.test(skill.id)) ||
    resolveSkillSourceType(skill.path) === "gloom"
  );
}

export function filterSkillsForProvider<T extends { path: string; id?: string; scope?: string }>(
  skills: T[],
  _legacyProvider: GloomProvider,
): T[] {
  return skills.filter(isGloomSkill);
}
