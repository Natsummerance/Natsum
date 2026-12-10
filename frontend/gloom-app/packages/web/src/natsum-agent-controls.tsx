import { useSyncExternalStore } from "react";
import { ComposerPermission } from "@natsum/dumps-plugins";
import type { Runtime } from "./natsum-offline.js";
import { usePlugins } from "./natsum-plugins.js";
import { kernelCapability } from "./natsum-capabilities.js";

// 权限请求与提问的原生 UI 已迁至 SessionPane 的时间线底部 dock
// （ui/src/v4/NatsumInteractionDock.tsx，复用原生 PermissionDialog/ElicitationDialog），
// 后台内核任务的确认轮询移入 natsum-chat.ts 的 createChat。本文件只保留
// composer 权限预设入口与工具活动概览。

export function AgentPermission({runtime}: {runtime: Runtime}) {
  const plugins = usePlugins(runtime);
  return <div className="natsum-dumps-theme flex items-center" data-testid="natsum-composer-tools">
    {plugins["ui-permission-presets"] ? <ComposerPermission adapter={runtime.modes.adapter}/> : <span>仅可查看</span>}
  </div>;
}

export function AgentControls({runtime, onOpenActivity}: {runtime: Runtime; onOpenActivity: () => void}) {
  const state = useSyncExternalStore(runtime.chat.subscribe, runtime.getView);
  const tools = state.turns.at(-1)?.tools ?? [];
  const children = tools.filter(tool => tool.name === "subagent");
  const running = tools.filter(tool => tool.state === "running");
  return <div className="natsum-dumps-theme flex items-center gap-2 min-w-0" data-testid="natsum-tool-overview">
    {state.mode.plan?.active && kernelCapability(runtime,"planMode") && <span>计划 · 只读</span>}
    {tools.length > 0 && <button type="button" className="text-ui-sm truncate hover:text-foreground"
      data-testid="natsum-tool-activity" onClick={onOpenActivity}>
      {running.length ? running.length + " 项执行中" : tools.length + " 项操作"}{children.length > 0 && " · " + children.length + " 个子代理"}
    </button>}
  </div>;
}