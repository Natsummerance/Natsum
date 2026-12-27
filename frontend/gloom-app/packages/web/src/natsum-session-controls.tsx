import { useTabStore } from "../../ui/src/store/TabStoreProvider.js";
import { useGloomIntl } from "@gloom/ui";
import { setPendingSettingsSectionIntent, setPendingSettingsPluginIntent } from "../../ui/src/lib/settingsNavigation.js";
import { DumpsNativeSlot } from "./natsum-native-dumps-host.js";
import { useEffect, useState, useSyncExternalStore } from "react";
import { Select, SelectContent, SelectTrigger, SelectValue } from "../../ui/src/components/ui/select.js";
import {activeKernel,kernelCapability} from "./natsum-capabilities.js";
import { ExecutorOptions } from "./natsum-executor-options.js";
import { requestLocal } from "./natsum-chat.js";
import type { Runtime } from "./natsum-offline.js";

export function SessionControls({runtime}: {runtime:Runtime}) {
  const english = useGloomIntl().locale === "en-US";
  const view = useSyncExternalStore(runtime.chat.subscribe,runtime.getView);
  const mode = view.mode;
  const openSettings = useTabStore(store=>store.openSettingsTab);
  useEffect(()=>{
    const open = (event:Event)=>{event.preventDefault();setPendingSettingsSectionIntent("modelProvider");openSettings();};
    const openSection=(event:Event)=>{
      const target=(event as CustomEvent<unknown>).detail;
      if(target==="mcps"||target==="skills")setPendingSettingsPluginIntent(target);
      else if(target==="modelProvider"||target==="general"||target==="subagents"||target==="agentBehavior"||target==="usage")
        setPendingSettingsSectionIntent(target);
      else return;
      event.preventDefault();openSettings();
    };
    window.addEventListener("natsum:open-model-settings",open);
    window.addEventListener("natsum:open-settings",openSection);
    return ()=>{
      window.removeEventListener("natsum:open-model-settings",open);
      window.removeEventListener("natsum:open-settings",openSection);
    };
  },[openSettings]);
  const [pending,setPending] = useState("");
  const [error,setError] = useState("");
  const kernel=activeKernel(runtime);
  async function select(id:string) {
    const item = runtime.info.executors?.find(e=>e.id===id);
    setError("");
    if (item?.installable && !item.ready) {
      setPending((english?"Downloading ":"正在下载 ")+item.name+"…");
      const failed = english?"Download failed. Try again.":"下载失败，请重新选择";
      try {
        const response = await requestLocal("kernels",{op:"prepare",id},AbortSignal.timeout(900000));
        const body = await response.json();
        if (!response.ok) throw Error(body.error?.message || failed);
        runtime.info.executors = body.value.executors;
      } catch(e){setError(e instanceof Error ? e.message : failed);return;}
      finally {setPending("");}
    }
    const failure=await runtime.selectExecutor(id,view.sessionId);
    if(runtime.getView().sessionId===view.sessionId)setError(failure??"");
  }
  // footer 只保留内核选择与预设座位。会话模式菜单按 DSH 方案拆分：
  // 计划/目标/工作流入＋菜单走原生斜杠标签（add-goal/add-workflow quick commands），
  // 团队进模型选择下拉，运行记录进会话框顶行 tab；目标/计划/子代理状态由 v4
  // ConversationStatusPanel 在输入框上方统一渲染（ZCode 原生布局），dock 内不再重复挂状态条。
  // 选中项反映用户选择，实际执行器仅作提示，自动路由后仍能显式选择同一内核。
  const last=view.turns.at(-1);
  const actual=runtime.info.executors?.find(item=>item.id===last?.executor);
  const hint=actual && (view.executor==="auto"||view.executor==="model")
    ? (last?.state==="running" ? english?"Using ":"正在使用 " : english?"Last used ":"上次使用 ")+actual.name:undefined;
  const catalog=runtime.getCatalogState();
  return <div className="flex min-w-0 flex-wrap items-center gap-1" data-testid="natsum-session-controls" data-effective-executor={kernel?.id}>
    <Select value={view.executor} onValueChange={id=>void select(id)} disabled={!!pending || view.phase==="running" || (runtime.info.modesEnabled&&mode.locked)}>
      <SelectTrigger variant="ghost" size="sm" className="min-w-0 max-w-full truncate" title={hint} aria-label={english?"Select kernel":"选择内核"} data-testid="natsum-executor"><SelectValue/></SelectTrigger>
      <SelectContent position="popper" align="start"><ExecutorOptions executors={runtime.info.executors}/></SelectContent>
    </Select>
    {kernelCapability(runtime,"dumpsModes") && <div className="flex items-center gap-1" data-testid="natsum-preset-control" data-locked={mode.presetLocked===true}>
      <div inert={mode.presetLocked===true} aria-disabled={mode.presetLocked===true}><DumpsNativeSlot kind="preset"/></div>
    </div>}
    {!!catalog.error&&<button type="button" title={catalog.error} disabled={catalog.loading}
      className="rounded-md px-2 py-1 text-ui-sm text-muted-foreground hover:bg-surface-hover"
      onClick={()=>void runtime.refreshModels().catch(()=>{})}>{catalog.loading ? english?"Refreshing…":"刷新中…" : english?"Retry model list":"重试模型目录"}</button>}
    {pending && <span role="status">{pending}</span>}
    {(error || mode.error) && <span role="alert">{error || mode.error}</span>}
  </div>;
}
