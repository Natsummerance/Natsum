import type { GloomProvider } from "@gloom/shared";

export const GLOOM_MODE_OPTION_LABEL_IDS: Record<GloomProvider, Record<string, string>> = {
  gloom: {
    default: "mode.label.gloom.default",
    build: "mode.label.gloom.build",
    edit: "mode.label.gloom.edit",
    plan: "mode.label.gloom.plan",
    yolo: "mode.label.gloom.yolo",
    guarded: "mode.label.gloom.guarded",
  },
};

export const GLOOM_MODE_OPTION_DESCRIPTION_IDS: Record<GloomProvider, Record<string, string>> = {
  gloom: {
    default: "mode.description.gloom.default",
    build: "mode.description.gloom.build",
    edit: "mode.description.gloom.edit",
    plan: "mode.description.gloom.plan",
    yolo: "mode.description.gloom.yolo",
    guarded: "mode.description.gloom.guarded",
  },
};

/** 审批框与输入框共用权限颜色，浅色/深色主题由语义 token 决定。 */
export function modeTriggerColor(mode: string) {
  if (mode === "guarded") return "text-icon-blue hover:text-icon-blue aria-expanded:text-icon-blue";
  if (mode === "yolo") return "text-warning hover:text-warning";
  return undefined;
}
