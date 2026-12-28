import { useMemo } from "react";
import { DumpsPermissionDefaults } from "@natsum/dumps-settings";
import { dumpsSettingsRequest, permissionPresets } from "./natsum-dumps-settings.js";
import type { Runtime } from "./natsum-offline.js";

export function SharedPermissionDefaults({runtime}: {runtime: Runtime}) {
  const source = useMemo(() => {
    const {adapter} = runtime.preferences;
    const options = permissionPresets.map(value => ({value, name: value}));
    return {
      getCatalog() {
        const saved = adapter.getSnapshot().values.defaultPermission;
        const defaultPreset = options.find(choice => choice.value === saved)?.value ?? (saved === undefined ? "workspace-write" : "read-only");
        return {options, defaultOptions: options, defaultPreset};
      },
      subscribe(listener: () => void) {
        let revision = adapter.getSnapshot().revision;
        return adapter.subscribe(() => {
          const next = adapter.getSnapshot().revision;
          if (revision !== next) { revision = next; listener(); }
        });
      },
      request: (action: string, args: unknown[]) => dumpsSettingsRequest(runtime, action, args),
    };
  }, [runtime]);
  return <DumpsPermissionDefaults source={source}/>;
}
