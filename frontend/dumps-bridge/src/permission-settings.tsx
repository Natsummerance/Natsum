import { useCallback, useEffect, useState, useSyncExternalStore, type ComponentType } from "react";
import { Context } from "@dumps/cordis";
import { createSnapshotStore } from "@dumps/dumps-client-store";
import { installIconSprite } from "../../references/dumps/packages/client/ui-theme/src/client/icon-sprite.ts";
import { SettingsDescribeMirror } from "../../references/dumps/packages/client/ui-settings/src/client/settings-mirror.ts";
import { PermissionRow, type PermissionRowProps } from "../../references/dumps/packages/client/ui-permission-presets/src/client/PermissionRow.tsx";
import { PermissionPresetSettingsController } from "../../references/dumps/packages/client/ui-permission-presets/src/client/settings-store.ts";
import { zh } from "../../references/dumps/packages/client/ui-permission-presets/src/client/locales.ts";
import "./dumps-theme.css";
import "./settings-surface.css";

interface Catalog {
  options: {value: string; name: string}[];
  defaultOptions: {value: string; name: string}[];
  defaultPreset: string;
}
interface PermissionSettingsSource {
  getCatalog(): Catalog;
  subscribe(listener: () => void): () => void;
  request(action: string, args: unknown[]): Promise<unknown>;
}
const labels: Record<string, string> = {...zh, close: "关闭"};
const t = (key: string) => labels[key] ?? key;
const Row = PermissionRow as ComponentType<Pick<PermissionRowProps, "usePermission" | "load" | "select" | "t">>;

function PermissionSetting({ controller }: {controller: PermissionPresetSettingsController}) {
  const snapshot = useSyncExternalStore(controller.store.subscribe, controller.store.getSnapshot);
  const load = useCallback(() => controller.load(), [controller]);
  const select = useCallback((preset: string) => controller.select(preset), [controller]);
  return <section className="natsum-dumps-theme natsum-dumps-settings" data-natsum-permission-default>
    <Row usePermission={selector => selector(snapshot)} load={load} select={select} t={t} />
  </section>;
}

export function DumpsPermissionDefaults({source}: {source: PermissionSettingsSource}) {
  const [binding, setBinding] = useState<{source: PermissionSettingsSource; controller: PermissionPresetSettingsController}>();
  useEffect(() => {
    // Both the native plugin and this embedded row use Dumps' settings mirror
    // and controller. The adapter supplies only Natsum's settings RPC and catalog.
    const ctx = new Context();
    installIconSprite(ctx, undefined);
    async function remote(action: string, args: unknown[]) {
      try {
        const result = await source.request(action, args) as {ok: boolean; error?: {message?: string}};
        if (result.ok) return result;
        return {ok: false, error: new Error(result.error?.message ?? "权限设置不可用")};
      } catch (error) {
        return {ok: false, error: error instanceof Error ? error : new Error("权限设置不可用")};
      }
    }
    const host = {remote: {settings: {
      describe: () => remote("settings/describe", []),
      mutate: (...args: unknown[]) => remote("settings/mutate", args),
    }}} as unknown as Context;
    const mirror = new SettingsDescribeMirror(host);
    const catalog = {store: createSnapshotStore({value: source.getCatalog()}), load: async () => source.getCatalog()};
    const controller = new PermissionPresetSettingsController(mirror, host, catalog);
    const stop = source.subscribe(() => {
      catalog.store.set({value: source.getCatalog()});
      void mirror.load();
    });
    setBinding({source, controller});
    return () => {
      stop();
      controller.dispose();
      void ctx.fiber.dispose().catch(() => {});
    };
  }, [source]);
  return binding?.source === source ? <PermissionSetting controller={binding.controller}/> : null;
}
