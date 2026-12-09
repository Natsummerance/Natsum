import { useTabStore } from "../../ui/src/store/TabStoreProvider.js";
import { setPendingSettingsSectionIntent } from "../../ui/src/lib/settingsNavigation.js";
import { DumpsNativeSlot } from "./natsum-native-dumps-host.js";
import { useEffect, useState, useSyncExternalStore } from "react";
import { Button } from "../../ui/src/components/ui/button.js";
import { Input } from "../../ui/src/components/ui/input.js";
import { Popover, PopoverContent, PopoverTrigger } from "../../ui/src/components/ui/popover.js";
import { Select, SelectContent, SelectTrigger, SelectValue } from "../../ui/src/components/ui/select.js";
import { ExecutorOptions } from "./natsum-executor-options.js";
import { AgentControls } from "./natsum-agent-controls.js";
import { ConversationBadges, ConversationTeam } from "@natsum/dumps-plugins";
import { NatsumWorkflowPanel } from "./natsum-workflow-panel.js";
import { requestLocal } from "./natsum-chat.js";
import { usePlugins } from "./natsum-plugins.js";
import type { Runtime } from "./natsum-offline.js";

export const presets = {standard:"标准模式", ptc:"PTC 模式", minimal:"极简模式", cordis:"创造模式"} as const;
export type InlineTool = "workflow" | "goal" | null;

export function SessionControls({runtime, inline, toggle, records}: {
  runtime:Runtime; inline:InlineTool; toggle:(tool:InlineTool)=>void; records:()=>void;
}) {
  const view = useSyncExternalStore(runtime.chat.subscribe,runtime.getView);
  const mode = view.mode;
  const openSettings = useTabStore(store=>store.openSettingsTab);
  useEffect(()=>{
    const open = (event:Event)=>{event.preventDefault();setPendingSettingsSectionIntent("modelProvider");openSettings();};
    window.addEventListener("natsum:open-model-settings",open);
    return ()=>window.removeEventListener("natsum:open-model-settings",open);
  },[openSettings]);
  const enabled = usePlugins(runtime);
  const [menu,setMenu] = useState(false);
  const [pending,setPending] = useState("");
  const [error,setError] = useState("");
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
      } catch(e) {setError(e instanceof Error ? e.message : "下载失败，请重新选择");return;}
      finally {setPending("");}
    }
    runtime.selectExecutor(id);
  }
  const disabled = mode.locked || !mode.connected;
  const active = mode.preset ?? "standard";
  return <div className="flex min-w-0 flex-wrap items-center gap-1">
    <Select value={view.executor} onValueChange={id=>void select(id)} disabled={!!pending || view.phase==="running"}>
      <SelectTrigger variant="ghost" size="sm" aria-label="选择内核" data-testid="natsum-executor"><SelectValue/></SelectTrigger>
      <SelectContent><ExecutorOptions executors={runtime.info.executors}/></SelectContent>
    </Select>
    <Popover open={menu} onOpenChange={setMenu}>
      <PopoverTrigger asChild><Button variant="ghost" size="sm">{presets[active]}</Button></PopoverTrigger>
      <PopoverContent side="top" align="start" className="max-h-[65dvh] overflow-auto p-2" aria-label="会话模式">
        {Object.entries(presets).map(([id,label])=><Button key={id} variant={active===id?"secondary":"ghost"} size="sm"
          className="w-full justify-start" disabled={disabled} aria-pressed={active===id} onClick={async()=>{
            if (!await runtime.modes.change("preset",{value:id})) setMenu(false);
          }}>{label}</Button>)}
        {mode.teamAvailable && enabled["ui-agent-team"]!==false && <div className="natsum-dumps-theme mt-1 border-t pt-2"><ConversationTeam adapter={runtime.modes.adapter}/></div>}
        {enabled["ui-plan"] && <Button variant="ghost" size="sm" className="w-full justify-start" disabled={disabled}
          aria-pressed={!!mode.plan?.active} onClick={async()=>{if (!await runtime.modes.change("plan",{active:!mode.plan?.active})) setMenu(false);}}>计划模式</Button>}
        {enabled["ui-goal"] && !mode.goal && <Button variant="ghost" size="sm" className="w-full justify-start" disabled={disabled}
          onClick={()=>{toggle(inline==="goal"?null:"goal");setMenu(false);}}>设定会话目标</Button>}
        <Button variant="ghost" size="sm" className="w-full justify-start" aria-pressed={inline==="workflow"}
          onClick={()=>{toggle(inline==="workflow"?null:"workflow");setMenu(false);}}>工作流</Button>
        <Button variant="ghost" size="sm" className="w-full justify-start" onClick={()=>{setMenu(false);records();}}>运行记录</Button>
      </PopoverContent>
    </Popover>
    <AgentControls runtime={runtime} onOpenActivity={records}/>
    {pending && <span role="status">{pending}</span>}
    {(error || mode.error) && <span role="alert">{error || mode.error}</span>}
  </div>;
}

export function SessionInline({runtime,tool,close}:{runtime:Runtime;tool:InlineTool;close:()=>void}) {
  const view = useSyncExternalStore(runtime.chat.subscribe,runtime.getView);
  const enabled = usePlugins(runtime);
  const [objective,setObjective] = useState("");
  return <>
    {view.mode.teamEnabled && view.turns.at(-1)?.tools?.some(t=>t.name==="subagent") &&
      <details><summary className="text-ui-sm">团队任务</summary><DumpsNativeSlot kind="team"/></details>}
    {tool==="workflow" && <section className="max-h-[48dvh] overflow-auto rounded-xl border border-border p-3" aria-label="会话工作流">
      <Button variant="ghost" size="sm" onClick={close}>收起工作流</Button>
      <NatsumWorkflowPanel chat={runtime.chat} workspace={runtime.info.root} selection={runtime.models.getSelection()} executor={view.executor}/>
    </section>}
    {tool==="goal" && !view.mode.goal && <form className="flex items-center gap-2 py-1" onSubmit={async e=>{
      e.preventDefault();if(objective.trim()&&!await runtime.modes.change("create",{objective})){setObjective("");close();}
    }}><Input autoFocus aria-label="会话目标" placeholder="本次会话要完成什么？" value={objective} maxLength={2048}
      onChange={e=>setObjective(e.target.value)}/><Button size="sm" disabled={!objective.trim() || view.mode.locked}>设定目标</Button>
      <Button type="button" size="sm" variant="ghost" onClick={close}>取消</Button></form>}
    {(view.mode.goal || view.mode.plan?.active) && <div className="natsum-dumps-theme"><ConversationBadges adapter={runtime.modes.adapter}
      plan={!!enabled["ui-plan"] && !!view.mode.plan?.active} goal={!!enabled["ui-goal"] && !!view.mode.goal}/></div>}
  </>;
}
