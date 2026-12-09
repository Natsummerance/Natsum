import { useTabStore } from "../../ui/src/store/TabStoreProvider.js";
import { setPendingSettingsSectionIntent } from "../../ui/src/lib/settingsNavigation.js";
import { DumpsNativeSlot } from "./natsum-native-dumps-host.js";
import { useEffect, useState, useSyncExternalStore } from "react";
import { Button } from "../../ui/src/components/ui/button.js";
import { Input } from "../../ui/src/components/ui/input.js";
import { Select, SelectContent, SelectTrigger, SelectValue } from "../../ui/src/components/ui/select.js";
import {activeKernel,kernelCapability} from "./natsum-capabilities.js";
import { ExecutorOptions } from "./natsum-executor-options.js";
import { AgentControls } from "./natsum-agent-controls.js";
import { ConversationBadges, ConversationMenu } from "@natsum/dumps-plugins";
import { NatsumWorkflowPanel } from "./natsum-workflow-panel.js";
import { requestLocal } from "./natsum-chat.js";
import { usePlugins } from "./natsum-plugins.js";
import type { Runtime } from "./natsum-offline.js";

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
  const [pending,setPending] = useState("");
  const [error,setError] = useState("");
  const kernel=activeKernel(runtime);
  const nativeFeatures=([
    ["nativeTools","内置工具"],["nativePlan","原生计划"],["nativeCompaction","原生压缩"],
    ["nativeSessionResume","会话续接"],["nativeApprovals","原生审批"],["nativeQuestions","交互问答"],
  ] as const).filter(([feature])=>!!kernel && kernelCapability(runtime,feature));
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
  return <div className="flex min-w-0 flex-wrap items-center gap-1" data-testid="natsum-session-controls" data-effective-executor={kernel?.id}>
    <Select value={view.executor} onValueChange={id=>void select(id)} disabled={!!pending || view.phase==="running"}>
      <SelectTrigger variant="ghost" size="sm" aria-label="选择内核" data-testid="natsum-executor"><SelectValue/></SelectTrigger>
      <SelectContent><ExecutorOptions executors={runtime.info.executors}/></SelectContent>
    </Select>
    {kernelCapability(runtime,"dumpsModes") && <div className="flex items-center gap-1" data-testid="natsum-preset-control" data-locked={mode.presetLocked===true}>
      <div inert={mode.presetLocked===true} aria-disabled={mode.presetLocked===true}><DumpsNativeSlot kind="preset"/></div>
      {mode.presetLocked && <span className="text-ui-xs text-foreground-subtle">预设已绑定 · 新建会话可切换</span>}
    </div>}
    <ConversationMenu adapter={runtime.modes.adapter} planAvailable={!!enabled["ui-plan"] && kernelCapability(runtime,"planMode")}
      goalAvailable={!!enabled["ui-goal"] && kernelCapability(runtime,"goals")}
      teamAvailable={kernelCapability(runtime,"teams")} workflowAvailable={kernelCapability(runtime,"workflow")} recordsAvailable={kernelCapability(runtime,"runRecords")} onPlan={()=>void runtime.modes.change("plan",{active:!mode.plan?.active})}
      onGoal={()=>toggle(inline==="goal"?null:"goal")} onWorkflow={()=>toggle(inline==="workflow"?null:"workflow")}
      onRecords={records}/>
    <AgentControls runtime={runtime} onOpenActivity={records}/>
    {nativeFeatures.length>0 && <span data-testid="natsum-native-capabilities" className="text-ui-xs text-foreground-subtle">{nativeFeatures.map(([,label])=>label).join(" · ")}</span>}
    {pending && <span role="status">{pending}</span>}
    {(error || mode.error) && <span role="alert">{error || mode.error}</span>}
  </div>;
}

export function SessionInline({runtime,tool,close}:{runtime:Runtime;tool:InlineTool;close:()=>void}) {
  const view = useSyncExternalStore(runtime.chat.subscribe,runtime.getView);
  const enabled = usePlugins(runtime);
  const [objective,setObjective] = useState("");
  return <>
    {kernelCapability(runtime,"teams") && view.mode.teamEnabled && view.turns.at(-1)?.tools?.some(t=>t.name==="subagent") &&
      <details><summary className="text-ui-sm">团队任务</summary><DumpsNativeSlot kind="team"/></details>}
    {tool==="workflow" && kernelCapability(runtime,"workflow") && <section className="max-h-[48dvh] overflow-auto rounded-xl border border-border p-3" aria-label="会话工作流">
      <Button variant="ghost" size="sm" onClick={close}>收起工作流</Button>
      <NatsumWorkflowPanel chat={runtime.chat} workspace={runtime.info.root} selection={runtime.models.getSelection()} executor={view.executor}/>
    </section>}
    {tool==="goal" && kernelCapability(runtime,"goals") && !view.mode.goal && <form className="flex items-center gap-2 py-1" onSubmit={async e=>{
      e.preventDefault();if(objective.trim()&&!await runtime.modes.change("create",{objective})){setObjective("");close();}
    }}><Input autoFocus aria-label="会话目标" placeholder="本次会话要完成什么？" value={objective} maxLength={2048}
      onChange={e=>setObjective(e.target.value)}/><Button size="sm" disabled={!objective.trim() || view.mode.locked}>设定目标</Button>
      <Button type="button" size="sm" variant="ghost" onClick={close}>取消</Button></form>}
    {(view.mode.goal || view.mode.plan?.active) && <div className="natsum-dumps-theme"><ConversationBadges adapter={runtime.modes.adapter}
      plan={!!enabled["ui-plan"] && !!view.mode.plan?.active && kernelCapability(runtime,"planMode")} goal={!!enabled["ui-goal"] && !!view.mode.goal && kernelCapability(runtime,"goals")}/></div>}
  </>;
}
