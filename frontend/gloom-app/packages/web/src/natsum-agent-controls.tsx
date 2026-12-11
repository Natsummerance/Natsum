import { ComposerPermission } from "@natsum/dumps-plugins";
import type { Runtime } from "./natsum-offline.js";
import { usePlugins } from "./natsum-plugins.js";

// 权限请求与提问的原生 UI 已迁至 SessionPane 的时间线底部 dock
// （ui/src/v4/NatsumInteractionDock.tsx，复用原生 PermissionDialog/ElicitationDialog），
// 后台内核任务的确认轮询移入 natsum-chat.ts 的 createChat。本文件只保留
// composer 权限预设入口。工具/子代理活动概览由原生时间线行与子代理卡片承载，
// 原生没有聚合芯片，故不再自绘。

export function AgentPermission({runtime}: {runtime: Runtime}) {
  const plugins = usePlugins(runtime);
  return <div className="natsum-dumps-theme flex items-center" data-testid="natsum-composer-tools">
    {plugins["ui-permission-presets"] ? <ComposerPermission adapter={runtime.modes.adapter}/> : <span>仅可查看</span>}
  </div>;
}