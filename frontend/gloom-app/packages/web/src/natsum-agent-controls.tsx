import { useEffect, useState, useSyncExternalStore } from "react";
import { ComposerPermission } from "@natsum/dumps-plugins";
import { Button } from "../../ui/src/components/ui/button.js";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../../ui/src/components/ui/dialog.js";
import type { Runtime } from "./natsum-offline.js";
import {localValue} from "./natsum-chat.js";
import type { Approval } from "./natsum-chat.js";
import { usePlugins } from "./natsum-plugins.js";

function ApprovalDialog({item}: {item: Approval}) {
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState("");
  const mcp = item.name.startsWith("mcp__");
  const decide = async (allow: boolean) => {
    if (waiting) return;
    setWaiting(true);
    try {
      const response = await fetch("/natsum-files/v1/natsum/approval", {
        method: "POST", redirect: "error", cache: "no-store", credentials: "omit",
        headers: {"Content-Type": "application/json", "X-Natsum-Intent": "1"},
        body: JSON.stringify({requestId: item.requestId, id: item.id, allow}), signal: AbortSignal.timeout(5000),
      });
      if (!response.ok) throw new Error((await response.json()).error?.message ?? "操作已过期");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "未确认本次操作");
      setWaiting(false);
    }
  };
  return <Dialog open onOpenChange={open => { if (!open) void decide(false); }}>
    <DialogContent className="natsum-approval" data-testid="natsum-approval" onInteractOutside={e => e.preventDefault()}>
      <DialogTitle>{mcp ? "允许此次 MCP 调用？" : "允许修改工作区？"}</DialogTitle>
      <DialogDescription className="break-all">{item.summary} · {mcp ? "仅批准以下参数" : "仅应用本次变更"}</DialogDescription>
      <pre className="overflow-auto rounded-lg border border-border bg-muted p-3 font-mono text-ui-sm select-text">{item.preview}</pre>
      {error && <p role="alert">{error}</p>}
      <div className="flex justify-end gap-2">
        <Button variant="outline" data-testid="natsum-deny" disabled={waiting} onClick={() => void decide(false)}>拒绝</Button>
        <Button data-testid="natsum-allow" disabled={waiting} onClick={() => void decide(true)}>允许一次</Button>
      </div>
    </DialogContent>
  </Dialog>;
}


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
    {state.mode.plan?.active && <span>计划 · 只读</span>}
    {tools.length > 0 && <button type="button" className="text-ui-sm truncate hover:text-foreground"
      data-testid="natsum-tool-activity" onClick={onOpenActivity}>
      {running.length ? running.length + " 项执行中" : tools.length + " 项操作"}{children.length > 0 && " · " + children.length + " 个子代理"}
    </button>}
  </div>;
}

export function CurrentApproval({runtime}: {runtime: Runtime}) {
  const state = useSyncExternalStore(runtime.chat.subscribe, runtime.getView);
  const [background,setBackground]=useState<Approval>();
  useEffect(()=>{
    let disposed=false,timer:ReturnType<typeof setTimeout>,revision=0;
    const read=async()=>{
      let delay=10000;
      try{
        const next=await localValue<{pendingApprovals:Approval[];activeJobs:number;historyRevision:number}>("gloom",{service:"runtime",method:"state"});
        if(disposed)return;
        setBackground(next.pendingApprovals[0]);
        if(next.historyRevision!==revision){revision=next.historyRevision;await runtime.refreshSessions();}
        if(next.activeJobs)delay=1000;
      }catch{/* A disconnected host is reported by the shared workspace status. */}
      if(!disposed)timer=setTimeout(()=>void read(),delay);
    };
    void read();return()=>{disposed=true;clearTimeout(timer);};
  },[runtime]);
  const item=state.approval || background;
  return item ? <ApprovalDialog key={item.id} item={item}/> : null;
}
