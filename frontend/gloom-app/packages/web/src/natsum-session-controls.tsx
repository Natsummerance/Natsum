import { useTabStore } from "../../ui/src/store/TabStoreProvider.js";
import { setPendingSettingsSectionIntent } from "../../ui/src/lib/settingsNavigation.js";
import { DumpsNativeSlot } from "./natsum-native-dumps-host.js";
import { useEffect, useState, useSyncExternalStore } from "react";
import { Select, SelectContent, SelectTrigger, SelectValue } from "../../ui/src/components/ui/select.js";
import {activeKernel,kernelCapability} from "./natsum-capabilities.js";
import { ExecutorOptions } from "./natsum-executor-options.js";
import { requestLocal } from "./natsum-chat.js";
import type { Runtime } from "./natsum-offline.js";

export function SessionControls({runtime}: {runtime:Runtime}) {
  const view = useSyncExternalStore(runtime.chat.subscribe,runtime.getView);
  const mode = view.mode;
  const openSettings = useTabStore(store=>store.openSettingsTab);
  useEffect(()=>{
    const open = (event:Event)=>{event.preventDefault();setPendingSettingsSectionIntent("modelProvider");openSettings();};
    window.addEventListener("natsum:open-model-settings",open);
    return ()=>window.removeEventListener("natsum:open-model-settings",open);
  },[openSettings]);
  const [pending,setPending] = useState("");
  const [error,setError] = useState("");
  const kernel=activeKernel(runtime);
  async function select(id:string) {
    const item = runtime.info.executors?.find(e=>e.id===id);
    setError("");
    if (item?.installable && !item.ready) {
      setPending("正在下载 "+item.name+"…");
      try {
        const response = await requestLocal("kernels",{op:"prepare",id},AbortSignal.timeout(900000));
        const body = await response.json();
        if (!response.ok) throw Error(body.error?.message || "下载失败，请重新选择");
        runtime.info.executors = body.value.executors;
      } catch(e){setError(e instanceof Error ? e.message : "下载失败，请重新选择");return;}
      finally {setPending("");}
    }
    runtime.selectExecutor(id);
  }
  // footer 只保留内核选择与预设座位。会话模式菜单按 DSH 方案拆分：
  // 计划/目标/工作流入＋菜单走原生斜杠标签（add-goal/add-workflow quick commands），
  // 团队进模型选择下拉，运行记录进会话框顶行 tab；目标/计划/子代理状态由 v4
  // ConversationStatusPanel 在输入框上方统一渲染（ZCode 原生布局），dock 内不再重复挂状态条。
  // 勾选与触发器文案跟随会话实际生效路由：显式选择即所选项；自动路由/模型自主选择
  // 时取最近一轮服务端确认的执行器（运行中取已请求执行器），无轮次回落到自动路由。
  // 状态行内核胶囊与此同源，三处显示一致。
  const lastTurn = view.turns.at(-1);
  // 「模型自主选择」也是显式选择，触发器必须如实显示，否则用户以为没选上。
  const explicitExecutor = view.executor !== "auto";
  const lastKernel = lastTurn?.executor || (lastTurn?.state === "running" ? lastTurn.requestedExecutor : undefined);
  const effectiveExecutor = explicitExecutor ? view.executor : (lastKernel || "auto");
  return <div className="flex min-w-0 flex-wrap items-center gap-1" data-testid="natsum-session-controls" data-effective-executor={kernel?.id}>
    <Select value={effectiveExecutor} onValueChange={id=>void select(id)} disabled={!!pending || view.phase==="running"}>
      <SelectTrigger variant="ghost" size="sm" aria-label="选择内核" data-testid="natsum-executor"><SelectValue/></SelectTrigger>
      <SelectContent position="popper" align="start"><ExecutorOptions executors={runtime.info.executors}/></SelectContent>
    </Select>
    {kernelCapability(runtime,"dumpsModes") && <div className="flex items-center gap-1" data-testid="natsum-preset-control" data-locked={mode.presetLocked===true}>
      <div inert={mode.presetLocked===true} aria-disabled={mode.presetLocked===true}><DumpsNativeSlot kind="preset"/></div>
    </div>}
    {pending && <span role="status">{pending}</span>}
    {(error || mode.error) && <span role="alert">{error || mode.error}</span>}
  </div>;
}