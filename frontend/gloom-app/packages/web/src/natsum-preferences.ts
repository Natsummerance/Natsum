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
    const base=state;
    if(expectedRevision!==base.revision)return false;
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        notify(await localValue<Preferences>("settings", {patch, expectedRevision}));
        return true;
      } catch (error) {
        if(!(error instanceof Error && "code" in error && error.code==="REVISION_CONFLICT"))throw error;
        notify(await localValue<Preferences>("settings", {}));
        // 其他窗口只更改了无关字段时可以合并。相同字段保留服务端新值，由用户决定是否重试。
        const keys=Object.keys(patch);
        if(keys.every(key=>JSON.stringify(state.values[key])===JSON.stringify(patch[key])))return true;
        if(keys.some(key=>JSON.stringify(state.values[key])!==JSON.stringify(base.values[key])))return false;
        expectedRevision=state.revision;
      }
    }
    return false;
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
  const originalSetting = <T,>(method: string, args: unknown[] = []) =>
    localValue<T>("gloom", {service: "setting", method, args});
  const settingService = {
    get: () => originalSetting("get"),
    async update(patch: Record<string, unknown>, expectedAccountSettings?: unknown) {
      const clearFields = Object.keys(patch).filter(key => patch[key] === undefined);
      // JSON cannot carry the original optional-field deletion operation.
      // Keep that sideband on the existing private setting bridge contract.
      await originalSetting("update", [patch, expectedAccountSettings ?? null, clearFields]);
      notify(await localValue<Preferences>("settings", {}));
    },
    getUserInstructions: () => originalSetting("getUserInstructions"),
    saveUserInstructions: (content: string) => originalSetting("saveUserInstructions", [content]),
    updateDataBaseDir: (newDir: string | undefined) => originalSetting("updateDataBaseDir", [newDir ?? null]),
  } as unknown as Parameters<typeof Root>[0]["services"]["settingService"];
  return { adapter, settingService, phases };
}
