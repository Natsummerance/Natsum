import { useEffect, useState, useSyncExternalStore } from "react";
import { ComposerPermission } from "@natsum/dumps-plugins";
import { Button } from "../../ui/src/components/ui/button.js";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../../ui/src/components/ui/dialog.js";
import type { Runtime } from "./natsum-offline.js";
import {localValue,natsumPath,natsumCredentials} from "./natsum-chat.js";
import {workspaceHeaders} from "./natsum-workspace.js";
import type { Approval,Question } from "./natsum-chat.js";
import { usePlugins } from "./natsum-plugins.js";
import {kernelCapability} from "./natsum-capabilities.js";
import {Input} from "../../ui/src/components/ui/input.js";

function QuestionDialog({item}:{item:Question}) {
  const [choices,setChoices]=useState<Record<string,string[]>>({});
  const [text,setText]=useState<Record<string,string>>({});
  const [waiting,setWaiting]=useState(false);
  const [error,setError]=useState("");
  const answers=Object.fromEntries(item.questions.map(question=>{
    const custom=question.allowFreeText===true ? text[question.id]?.trim() : "";
    const selected=choices[question.id] ?? [];
    return [question.id,question.multiple ? [...selected,...(custom?[custom]:[])] : custom || selected[0] || ""];
  }));
  const complete=item.questions.length>0 && Object.values(answers).every(value=>value.length>0);
  async function submit(cancelled=false) {
    if(waiting || (!cancelled&&!complete))return;
    setWaiting(true);setError("");
    try{await localValue("question",{requestId:item.requestId,id:item.id,answers:cancelled?{}:answers,...(cancelled?{cancelled:true}:{})});}
    catch(reason){setWaiting(false);setError(reason instanceof Error?reason.message:"未能提交回答");}
  }
  return <Dialog open onOpenChange={open=>{if(!open)void submit(true);}}>
    <DialogContent className="natsum-approval" data-testid="natsum-question" onInteractOutside={event=>event.preventDefault()}>
      <DialogTitle>需要你的回答</DialogTitle>
      <DialogDescription>选项来自当前内核。提交后继续本次任务。</DialogDescription>
      <form className="space-y-4 overflow-auto" onSubmit={event=>{event.preventDefault();void submit();}}>
        {item.questions.map(question=><fieldset key={question.id} disabled={waiting} className="space-y-2" data-question-id={question.id}>
          <legend className="mb-2 text-ui-base font-medium">{question.question}</legend>
          {question.options?.map(option=><label key={option.id} className="flex cursor-pointer items-start gap-2 rounded-lg border border-border p-3 text-ui-base">
            <input type={question.multiple?"checkbox":"radio"} name={question.id} value={option.id} className="mt-1" checked={(choices[question.id]??[]).includes(option.id)}
              onChange={event=>{
                const selected=choices[question.id]??[];
                setChoices({...choices,[question.id]:question.multiple?(event.target.checked?[...selected,option.id]:selected.filter(id=>id!==option.id)):[option.id]});
                if(!question.multiple)setText({...text,[question.id]:""});
              }}/>
            <span>{option.label}{option.description&&<span className="mt-1 block text-ui-sm text-foreground-subtle">{option.description}</span>}</span>
          </label>)}
          {question.allowFreeText===true&&<Input className="compact-web:text-mobile-input-safe" aria-label={question.question+" · 补充回答"} placeholder="输入回答" value={text[question.id]??""}
            onChange={event=>{setText({...text,[question.id]:event.target.value});if(!question.multiple)setChoices({...choices,[question.id]:[]});}}/>}
        </fieldset>)}
        {error&&<p role="alert" className="text-ui-sm text-destructive">{error}</p>}
        <div className="flex justify-end gap-2"><Button type="button" variant="outline" disabled={waiting} onClick={()=>void submit(true)}>取消本次提问</Button>
          <Button type="submit" disabled={waiting||!complete}>提交回答</Button></div>
      </form>
    </DialogContent>
  </Dialog>;
}

function ApprovalDialog({item}: {item: Approval}) {
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState("");
  const mcp = item.name.startsWith("mcp__");
  const decide = async (allow: boolean) => {
    if (waiting) return;
    setWaiting(true);
    try {
      const response = await fetch(natsumPath("/natsum-files/v1/natsum/approval"), {
        method: "POST", redirect: "error", cache: "no-store", credentials: natsumCredentials(),
        headers: {"Content-Type": "application/json", ...workspaceHeaders(), "X-Natsum-Intent": "1"},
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
    {state.mode.plan?.active && kernelCapability(runtime,"planMode") && <span>计划 · 只读</span>}
    {tools.length > 0 && <button type="button" className="text-ui-sm truncate hover:text-foreground"
      data-testid="natsum-tool-activity" onClick={onOpenActivity}>
      {running.length ? running.length + " 项执行中" : tools.length + " 项操作"}{children.length > 0 && " · " + children.length + " 个子代理"}
    </button>}
  </div>;
}

export function CurrentApproval({runtime}: {runtime: Runtime}) {
  const state = useSyncExternalStore(runtime.chat.subscribe, runtime.getView);
  const [background,setBackground]=useState<Approval>();
  const [backgroundQuestion,setBackgroundQuestion]=useState<Question>();
  useEffect(()=>{
    let disposed=false,timer:ReturnType<typeof setTimeout>,revision=0;
    const read=async()=>{
      let delay=10000;
      try{
        const next=await localValue<{pendingApprovals:Approval[];pendingQuestions?:Question[];activeJobs:number;historyRevision:number}>("gloom",{service:"runtime",method:"state"});
        if(disposed)return;
        setBackground(next.pendingApprovals[0]);
        setBackgroundQuestion(next.pendingQuestions?.[0]);
        if(next.historyRevision!==revision){revision=next.historyRevision;await runtime.refreshSessions();}
        if(next.activeJobs)delay=1000;
      }catch{/* A disconnected host is reported by the shared workspace status. */}
      if(!disposed)timer=setTimeout(()=>void read(),delay);
    };
    void read();return()=>{disposed=true;clearTimeout(timer);};
  },[runtime]);
  const item=state.approval || background;
  const question=state.question || backgroundQuestion;
  return question ? <QuestionDialog key={question.id} item={question}/> : item ? <ApprovalDialog key={item.id} item={item}/> : null;
}
