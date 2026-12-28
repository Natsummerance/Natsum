import { FolderOpen, LoaderCircle, Undo2 } from "lucide-react";
import { useEffect, useState } from "react";
import type { StorageControl, StorageKey, StorageView } from "@/NatsumIntegration.js";
import { SettingsGroupCard, SettingsRow } from "@/settings/SettingsPageParts.js";
import { Button } from "@/components/ui/button.js";

const rows = [
  ["application", "应用"],
  ["data", "会话与知识库"],
  ["plugins", "插件"],
] as const;

export function DesktopStorageRows({ storage }: { storage: StorageControl }) {
  const [view, setView] = useState<StorageView>();
  const [busy, setBusy] = useState<StorageKey | "save">();
  const [error, setError] = useState<string>();
  useEffect(() => {
    let active = true;
    void storage("get")
      .then((data) => {
        if (active) setView(data);
      })
      .catch(() => {
        if (active) setError("目录不可用");
      });
    return () => {
      active = false;
    };
  }, [storage]);

  async function change(action: "pick" | "undo" | "apply", key?: StorageKey) {
    setBusy(key ?? "save");
    setError(undefined);
    try {
      const data = await storage(action, key);
      if (data?.error) setError(data.error);
      else if (data) setView(data);
    } catch {
      setError("目录不可用");
    } finally {
      setBusy(undefined);
    }
  }
  if (!view?.available) return null;
  const dirty = rows.some(([key]) => view.next && view.next[key] !== view.current?.[key]);
  return (
    <SettingsGroupCard>
      {rows.map(([key, title]) => {
        const location = view.next?.[key] ?? view.current?.[key];
        return (
          <SettingsRow
            key={key}
            searchId={key === "data" ? "settings.dataBaseDir" : undefined}
            label={title}
            description={
              <div className="truncate select-text" title={location} dir="auto">
                {location}
              </div>
            }
            control={
              <>
                {view.edited?.includes(key) && (
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={title + "撤销"}
                    disabled={!!busy}
                    onClick={() => void change("undo", key)}
                  >
                    <Undo2 className="size-4" />
                  </Button>
                )}
                <Button
                  variant="outline"
                  size="icon"
                  disabled={!!busy}
                  aria-label={"更改" + title + "目录"}
                  data-testid={"storage-folder-" + key}
                  onClick={() => void change("pick", key)}
                >
                  {busy === key ? (
                    <LoaderCircle className="size-4 animate-spin" />
                  ) : (
                    <FolderOpen className="size-4" />
                  )}
                </Button>
              </>
            }
          />
        );
      })}
      {(dirty || error) && (
        <div className="flex items-center justify-end gap-3 border-t border-border px-4 py-3">
          {error && (
            <span role="alert" className="mr-auto text-ui-sm text-destructive">
              {error}
            </span>
          )}
          {dirty && (
            <Button size="sm" disabled={!!busy} onClick={() => void change("apply")}>
              移动并重启
            </Button>
          )}
        </div>
      )}
    </SettingsGroupCard>
  );
}
