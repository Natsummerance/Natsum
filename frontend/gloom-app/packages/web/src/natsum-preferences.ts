import { localValue } from "./natsum-chat.js";
import type { Root } from "@gloom/ui";

export type Preferences = { revision: number; values: Record<string, unknown> };
export const pluginIds = ["ui-sidebar-files", "ui-sidebar-terminal", "ui-plan", "ui-goal", "ui-trajectory", "ui-permission-presets"] as const;
export function enabledPlugins({ values }: Preferences) {
  return Object.fromEntries(pluginIds.map(id => [id, values["plugin." + id] !== false])) as Record<typeof pluginIds[number], boolean>;
}

export function createPreferences(initial: Preferences) {
  let state = initial;
  const listeners = new Set<() => void>();
  function notify(next: Preferences) {
    if (next.revision < state.revision) return;
    state = next;
    for (const listener of listeners) listener();
  }
  async function save(patch: Record<string, unknown>, expectedRevision = state.revision) {
    try {
      notify(await localValue<Preferences>("settings", {patch, expectedRevision}));
      return true;
    } catch (error) {
      notify(await localValue<Preferences>("settings", {}));
      if (expectedRevision !== state.revision) return false;
      throw error;
    }
  }
  const adapter = {
    getSnapshot: () => state,
    subscribe(listener: () => void) { listeners.add(listener); return () => listeners.delete(listener); },
    save,
  };
  // Runtime phases reflect mounted slots. Enabled plugins can be idle until opened.
  const mounted = new Map<string, number>();
  const phases = {
    subscribe: adapter.subscribe,
    active(id: string) { return !!mounted.get(id); },
    mount(ids: string[]) {
      const adjust = (n: number) => {
        ids.forEach(id => mounted.set(id, (mounted.get(id) ?? 0) + n));
        notify({...state});
      };
      adjust(1);
      return () => adjust(-1);
    },
  };
  const filePath = "Natsum · 当前工作区";
  const settingService = {
    async get() {
      const entries = Object.entries(state.values).filter(([key]) => key.startsWith("gloom."));
      // This workspace has its own provider catalog; there is no legacy OAuth domain to migrate.
      return {locale: "zh-CN", providerFamilyDomainMigrated: true, ...Object.fromEntries(entries.map(([key, value]) => [key.slice(6), value]))};
    },
    async update(patch: Record<string, unknown>) {
      const local = Object.fromEntries(Object.entries(patch).map(([key, value]) => ["gloom." + key, value]));
      if (!await save(local)) throw new Error("设置已在其它窗口更新，请重新确认");
    },
    async getUserInstructions() { return {filePath, content: String(state.values.userInstructions ?? "")}; },
    async saveUserInstructions(content: string) {
      if (!await save({userInstructions: content})) throw new Error("自定义指令已在其它窗口更新");
      return {filePath};
    },
    async updateDataBaseDir() { throw new Error("请通过启动配置指定 Natsum 数据目录"); },
  } as unknown as Parameters<typeof Root>[0]["services"]["settingService"];
  return { adapter, settingService, phases };
}
