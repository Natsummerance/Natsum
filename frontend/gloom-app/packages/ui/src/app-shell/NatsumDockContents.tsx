import { XIcon } from "lucide-react";
import { Button } from "@/components/ui/button.js";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs.js";
import type { NatsumDock } from "@/NatsumIntegration.js";

/** Workspace tools share the original shell's resizable right pane and retain their tab state. */
export function NatsumDockContents({dock, compact = false}: {dock: NatsumDock; compact?: boolean}) {
  const panels = dock.openPanels.flatMap(id => {
    const panel = dock.panels.find(candidate => candidate.id === id);
    return panel ? [panel] : [];
  });
  const active = panels.find(panel => panel.id === dock.active);
  if (!active) return null;
  return <aside aria-label="工作区工具" data-testid="natsum-dock"
    className={`flex min-h-0 min-w-0 flex-col overflow-hidden rounded-[var(--workspace-panel-radius)] border border-border bg-background ${compact ? "h-[45dvh] shrink-0" : "h-full"}`}>
    <Tabs value={active.id} onValueChange={dock.onOpen} className="min-h-0 flex-1 flex-col">
      <div className="flex min-w-0 items-center gap-1 border-b border-border px-2">
        <TabsList variant="line" aria-label="工作区标签" className="min-w-0 flex-1 justify-start overflow-x-auto">
          {dock.panels.map(panel =>
            <TabsTrigger key={panel.id} value={panel.id} className="shrink-0" data-testid={"natsum-dock-tab-"+panel.id}>
              <span data-testid={"natsum-dock-open-"+panel.id}>{panel.title}</span>
            </TabsTrigger>)}
        </TabsList>
        <Button variant="ghost" size="icon-sm" aria-label={"关闭"+active.title} data-testid="natsum-dock-close"
          onClick={() => dock.onClose(active.id)}><XIcon className="size-4"/></Button>
      </div>
      {panels.map(panel =>
        <TabsContent key={panel.id} forceMount value={panel.id} hidden={panel.id!==active.id}
          data-testid={"natsum-dock-panel-"+panel.id} className="min-h-0 overflow-auto p-3 data-[state=inactive]:hidden">
          {panel.content}
        </TabsContent>)}
    </Tabs>
  </aside>;
}
