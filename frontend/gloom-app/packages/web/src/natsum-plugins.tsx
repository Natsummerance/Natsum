import { useEffect, useState, useSyncExternalStore } from "react";
import { DumpsTerminal } from "@natsum/dumps-settings";
import { localValue } from "./natsum-chat.js";
import { DumpsPluginSurface } from "@natsum/dumps-plugins";
import { Button } from "../../ui/src/components/ui/button.js";
import { Input } from "../../ui/src/components/ui/input.js";
import { enabledPlugins } from "./natsum-preferences.js";
import { kernelCapabilityAny } from "./natsum-capabilities.js";
import type { Runtime } from "./natsum-offline.js";

export function usePlugins(runtime: Runtime) {
  const prefs = runtime.preferences.adapter;
  return enabledPlugins(useSyncExternalStore(prefs.subscribe, prefs.getSnapshot));
}
export function MountedPlugins({runtime, ids}: {runtime: Runtime; ids: string}) {
  useEffect(() => runtime.preferences.phases.mount(ids.split(",").filter(Boolean)), [runtime, ids]);
  return null;
}
export function SessionTools({runtime}: {runtime: Runtime}) {
  const view = useSyncExternalStore(runtime.chat.subscribe, runtime.getView);
  return <SessionToolsContent key={view.sessionId} runtime={runtime} view={view}/>;
}

function SessionToolsContent({runtime, view}: {runtime: Runtime; view: ReturnType<Runtime["getView"]>}) {
  const [goalStatus, setGoalStatus] = useState("");
  const [objective, setObjective] = useState("");
  const enabled = usePlugins(runtime);
  const mode = view.mode;
  const locked = !mode.connected || mode.locked;
  return <section className="natsum-plugins min-w-0" style={{width:"100%", height:"auto"}}
    data-testid="natsum-dumps-plugins">
      <div className="natsum-plugin-actions">
        {enabled["ui-plan"] && kernelCapabilityAny(runtime,"planMode") && !mode.plan?.active && <Button variant="outline" disabled={locked}
          onClick={() => void runtime.modes.change("plan", {active: true})}>开启计划模式</Button>}
        {enabled["ui-goal"] && !mode.goal && <form onSubmit={async event => {
          event.preventDefault();
          if (objective.trim() && !await runtime.modes.change("create", {objective})) setObjective("");
        }}>
          <Input aria-label="会话目标" value={objective} maxLength={2048} onChange={event => setObjective(event.target.value)}/>
          <Button type="submit" variant="outline" disabled={locked || !objective.trim()}>设定目标</Button>
        </form>}
        {mode.error && <p role="alert">{mode.error}</p>}
      </div>
      <MountedPlugins runtime={runtime} ids={mode.connected ? Object.entries(enabled)
        .filter(([id, on]) => on && id !== "ui-sidebar-files" && id !== "ui-sidebar-terminal" && (id !== "ui-goal" || goalStatus === "active"))
        .map(([id]) => id).join(",") : ""}/>
      <DumpsPluginSurface onNativeGoalStatus={setGoalStatus} connected={mode.connected} sessionId={view.sessionId} turns={view.turns}
        enabled={enabled} modeAdapter={runtime.modes.adapter}/>
  </section>;
}

const terminalCall = (params: object) => localValue<{id: string; data: string; exited: boolean}>("terminal", params);

export function WorkspaceTerminal({runtime}: {runtime: Runtime}) {
  const enabled = usePlugins(runtime);
  if (!runtime.info.terminalEnabled || !enabled["ui-sidebar-terminal"]) {
    return <p role="status" className="text-ui-sm text-muted-foreground">当前工作区未启用终端。</p>;
  }
  return <section aria-label="工作区只读终端" data-testid="natsum-workspace-terminal"
    className="natsum-dumps-theme flex min-h-0 h-full flex-col gap-2">
    <p className="text-ui-sm text-muted-foreground">终端可读取当前工作区。关闭终端面板会结束该终端。</p>
    <MountedPlugins runtime={runtime} ids="ui-sidebar-terminal"/>
    <div className="min-h-0 flex-1 overflow-auto"><DumpsTerminal key={runtime.info.root} call={terminalCall}/></div>
  </section>;
}

export function AttachText({runtime, path}: {runtime: Runtime; path: string}) {
  const view = useSyncExternalStore(runtime.chat.subscribe, runtime.getView);
  const enabled = usePlugins(runtime);
  if (!enabled["ui-permission-presets"]) return null;
  return <Button variant="outline" size="sm" disabled={view.mode.locked || !view.mode.connected}
    onClick={async () => {
      if (view.selectedFile === path) { runtime.attach(); return; }
      if (runtime.getView().sessionId !== view.sessionId) return;
      runtime.attach(path);
    }}>{view.selectedFile === path ? "移除附件" : "添加到当前任务"}</Button>;
}
