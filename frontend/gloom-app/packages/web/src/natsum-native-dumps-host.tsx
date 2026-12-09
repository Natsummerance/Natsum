import { lastContext, projectPerformance } from "@natsum/dumps-performance";
import { createContext, useContext, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { Button } from "../../ui/src/components/ui/button.js";
import { Input } from "../../ui/src/components/ui/input.js";
import { localValue } from "./natsum-chat.js";
import { fileService } from "./natsum-files.js";
import { disposeTerminals, terminalRequest } from "./natsum-dumps-terminal.js";
import { dumpsSettingsRequest } from "./natsum-dumps-settings.js";
import { listWebProviders } from "./natsum-web-providers.js";
import type { Runtime } from "./natsum-offline.js";

const scope = "natsum.dumps.v1";
type Plugin = {id: string; state: string; missing: string[]; dependencies: string[]; dependents: string[]; unavailable: string[]; canToggle: boolean; error?: string};
type InspectProvider = {id:string;description:string;methods:{name?:string;id?:string}[]};
type Audit = {plugins: Plugin[]; inspectProviders?:InspectProvider[]; unavailable: string[]; mounted: boolean; error?: string};
type Fields = Record<string, unknown>;
const fields = (item: unknown): Fields => item && typeof item === "object" && !Array.isArray(item) ? item as Fields : {};
const string = (v: unknown) => typeof v === "string" ? v : "";
const ok = (value: unknown) => ({ok: true, value});
const fail = (message: string) => ({ok: false, error: {code: "natsum/unavailable", message, details: {}}});

function snapshot(runtime: Runtime, requestIds: Map<string, string>) {
  const view = runtime.getView();
  const preferences = runtime.preferences.adapter.getSnapshot();
  const stored = preferences.values.natsumDumpsDisabledPlugins;
  const disabledPlugins = Array.isArray(stored) ? stored.filter(item=>typeof item==="string") : [];
  // The list carries metadata only. The parent supplies messages only after an explicit selection.
  const sessions = runtime.sharedSessions().map(({id,title,createdAt,updatedAt,turnCount})=>({id,title,createdAt,updatedAt,turnCount}));
  return {sessions,metrics:{...projectPerformance(view.turns), contextPressure:lastContext(view.turns.at(-1),runtime.catalog)},
    root: runtime.info.root, executor: view.executor, executors: runtime.info.executors?.filter(e=>e.ready), sessionId: view.sessionId, mode: view.mode, settingsRevision: preferences.revision, disabledPlugins, selection: runtime.models.getSelection(),
    models: runtime.catalog.map(({provider,id,name,efforts,defaultEffort,loaded,loading,engine,maxOutputTokens,contextWindow}) =>
      ({provider,id,name,efforts,defaultEffort,loaded,loading,engine,maxOutputTokens,contextWindow})),
    turns: view.turns.map(({id,text,textAttachments,answer,model,provider,effort,state,started,ended,firstToken,usage,error,tools,workflowStep}) =>
      ({id,text,files:textAttachments?.map(({ref,fileName,bytes})=>({attachmentId:ref,name:fileName,bytes})),answer,model,provider,effort,state,started,ended,firstToken,usage,error,tools,workflowStep,rpcId: requestIds.get(id)}))};
}

async function fileRequest(root: string, action: string, args: unknown[]) {
  const raw = typeof args[1] === "string" ? args[1] : string(args[0]);
  const path = raw === "." || !raw ? root : raw.startsWith("/") ? raw : root + "/" + raw;
  if ((path !== root && !path.startsWith(root + "/")) || path.includes("\0") || path.split("/").includes(".."))
    return fail("只能访问已打开的 Natsum 工作区");
  if (action === "workspaceFiles/list") {
    const entries = await fileService.readdir({path});
    return ok({path:path===root?"":path.slice(root.length+1),entries:entries.map(({name,type,isSymbolicLink})=>({name,type:isSymbolicLink?"symlink":type})),truncated:false});
  }
  const range = fields(args[2] ?? args[1]);
  const offset = Math.max(1,Math.floor(Number(range.offset)||1));
  const limit = Math.max(1,Math.min(1000,Math.floor(Number(range.limit)||200)));
  const chunk = await fileService.readTextFile({path,offset:0,length:128*1024});
  if (chunk.isBinary) return fail("文件不是可预览的文本");
  const hash = await crypto.subtle.digest("SHA-256",new TextEncoder().encode(chunk.content));
  const version = Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,"0")).join("") + "-" + chunk.totalBytes;
  const stat = {absolutePath:chunk.path,version,bytes:chunk.totalBytes};
  if (action === "workspaceFiles/stat") return ok(stat);
  const lines = chunk.content.match(/[^\n]*\n|[^\n]+$/g) ?? [];
  const page = lines.slice(offset - 1,offset - 1 + limit);
  if (chunk.truncated && !page.length) return fail("超出当前文本预览范围，请在 Natsum 文件面板继续查看");
  return ok({...stat,offset,text:page.join(""),lines:page.length,eof:!chunk.truncated && offset - 1 + page.length >= lines.length});
}

async function dispatch(runtime: Runtime, msg: Fields, requestIds: Map<string,string>) {
  const {sessionId, turns, mode} = runtime.getView();
  if (msg.sessionId !== sessionId) return fail("当前会话已切换");
  const args: unknown[] = Array.isArray(msg.args) ? msg.args : [];
  const input = fields(args[0]);
  if (input.sessionId && input.sessionId !== sessionId) return fail("仅支持当前会话");
  const action = string(msg.action);
  if (action === "web/listProviders") return ok(await listWebProviders());
  if (action === "forgePanel/natsum" && args[0]===sessionId) return ok(await localValue("forge",fields(args[1])));
  if (action.startsWith("terminal/")) return terminalRequest(runtime,action,args);
  if (action.startsWith("settings/") || ["credentials/describe","commands/list","skills/list"].includes(action))
    return dumpsSettingsRequest(runtime,action,args);
  switch (msg.action) {
    case "session/open": {
      const id=string(args[0]);
      if (!id || !runtime.sharedSessions().some(row=>row.id===id)) return fail("Natsum 中找不到此会话");
      if (id!==sessionId && !await runtime.openSharedSession(id)) return fail(runtime.getView().notice || "无法切换会话");
      return ok({sessionId:id});
    }
    case "session/search": {
      const query=string(input.query).trim();
      if (!query) return ok({items:[],hasMore:false});
      const hits=await runtime.searchSharedSessions(query);
      return ok({items:hits.slice(0,20).map(row=>({sessionId:row.id,snippet:(string(fields(row).searchSnippet)||row.title).slice(0,240)})),hasMore:hits.length>20});
    }
    case "agentTeams/setEnabled": {
      if (args[0]!==sessionId || typeof args[1]!=="boolean") return fail("团队模式参数无效");
      const error = await runtime.modes.adapter.selectTeamMode(sessionId,args[1]);
      return error ? fail(error) : ok(undefined);
    }
    case "agentPresets/select": {
      const id=string(args[1]);
      if (args[0]!==sessionId || turns.at(-1)?.state==="running" || (id!=="auto" && !runtime.info.executors?.some(e=>e.ready && e.id===id)))
        return fail("此执行器暂不可用");
      runtime.selectExecutor(id);
      return runtime.getView().executor===id ? ok(id) : fail("无法切换执行器");
    }
    case "workspaceFiles/search":
      if (args[0]!==sessionId) return fail("当前会话已切换");
      return ok(await localValue("search-files",fields(args[1])));
    case "plugins/save": {
      const [disabled,revision] = args;
      if (!Array.isArray(disabled) || disabled.length>150 || disabled.some(id=>typeof id!=="string" || !/^@dumps\/dumps-[a-z0-9-]+$/.test(id))
        || !Number.isSafeInteger(revision)) return fail("插件清单无效");
      const prior = runtime.preferences.adapter.getSnapshot().values;
      const saved = await runtime.preferences.adapter.save({natsumDumpsDisabledPlugins:disabled},Number(revision));
      if (!saved) return fail("设置已更新，请重新打开插件工作台");
      const updated = runtime.preferences.adapter.getSnapshot().values;
      if (updated["plugin.ui-sidebar-terminal"]===false) disposeTerminals(runtime);
      if (updated["plugin.ui-sidebar-files"]===false || updated["plugin.ui-permission-presets"]===false) runtime.attach();
      if (!mode.locked && (["ui-goal","ui-plan","ui-permission-presets"].some(key=>prior["plugin."+key]!==updated["plugin."+key]) ||
          JSON.stringify(prior.natsumDumpsDisabledPlugins)!==JSON.stringify(updated.natsumDumpsDisabledPlugins)))
        await runtime.modes.bind(sessionId);
      return ok(true);
    }
    case "commands/execute": {
      if (args[0] !== sessionId) return fail("当前会话已切换");
      const line = string(args[1]).trim();
      const parts = /^\/(plan|permission|goal)(?:\s+([\s\S]+))?$/.exec(line);
      if (!parts) return dumpsSettingsRequest(runtime,action,args);
      const [,command,value] = parts;
      let error: string | null;
      if (command === "plan" && (!value || value === "on" || value === "off")) {
        error = await runtime.modes.change("plan",{active: value ? value === "on" : !mode.plan?.active},sessionId);
      } else if (command === "permission" && value) {
        if (value==="danger-full-access" && args[3]!=="confirmed-by-picker")
          return fail("请在输入栏的权限菜单中选择完全访问，阅读风险提示并确认。");
        error = await runtime.modes.change("permission",{value},sessionId);
      } else if (command === "goal" && value) {
        error = await runtime.modes.change("create",{objective:value},sessionId);
      } else return fail("命令参数无效");
      return error ? fail(error) : ok({commandId:crypto.randomUUID(),result:{kind:"success"}});
    }
    case "files/release": {
      runtime.chat.textFiles.release(string(args[0]),string(args[1]));
      return ok(true);
    }
    case "files/stage": {
      if (!(args[0] instanceof File)) return fail("请选择本地文本文件");
      const ref = await runtime.chat.textFiles.put(sessionId,args[0]);
      return ok({receiptId:ref.ref,file:{attachmentId:ref.ref,name:ref.fileName,bytes:ref.bytes}});
    }
    case "session/prompt": {
      if (!Array.isArray(input.content)) return fail("消息内容格式错误");
      const blocks = input.content.map(fields);
      if (blocks.some(item => item.type !== "text" && item.type !== "file")) return fail("此输入通路支持文字和 UTF-8 文本文件");
      const text = blocks.filter(item=>item.type==="text").map(item=>string(item.text)).join("\n");
      const attachments = blocks.filter(item=>item.type==="file").map(item=>runtime.chat.textFiles.reference(sessionId,string(item.receiptId)));
      if (!text.trim() && !attachments.length) return fail("请输入内容或添加文本文件");
      const submitted = await runtime.chat.send(text,{attachments});
      if (submitted !== "sent") return fail(runtime.getView().notice || "请在 Natsum 选择已加载的模型，或等待当前任务完成");
      const turn = runtime.getView().turns.at(-1);
      if (turn && typeof input.requestId === "string") requestIds.set(turn.id,input.requestId);
      return ok({accepted:true});
    }
    case "session/cancel":
      if (turns.at(-1)?.state !== "running") return fail("没有运行中的任务");
      runtime.chat.stop();
      return ok({accepted:true});
    case "session/create": {
      if (turns.at(-1)?.state === "running") return fail("请等当前任务结束后再新建会话");
      const preset = string(input.agentPreset);
      if (preset && preset!=="auto" && !runtime.info.executors?.some(e=>e.ready && e.id===preset)) return fail("所选执行器不可用");
      if (!await runtime.openSharedSession()) return fail(runtime.getView().notice || "新建会话失败");
      if (preset) runtime.selectExecutor(preset);
      const next = runtime.getView().sessionId;
      return next !== sessionId ? ok({sessionId:next}) : fail("新建会话失败");
    }
    case "models/openLocalSettings": {
      const trigger = document.querySelector<HTMLButtonElement>('[data-testid="natsum-engine"]');
      if (!trigger || !trigger.isConnected) return fail("本机模型设置未就绪");
      trigger.click();
      return ok(true);
    }
    case "session/selectModel": {
      const model = runtime.catalog.find(m=>m.id===input.model && m.provider===input.provider);
      if (!model?.loaded || turns.at(-1)?.state==="running") return fail("请先在 Natsum 加载模型或等待任务完成");
      const effort = string(input.reasoningEffort) || model.defaultEffort;
      if (model.efforts.length && (!effort || !model.efforts.includes(effort))) return fail("模型不支持该思考档位");
      const selected=runtime.models.modelSelectionService.applyNatsumSelection({providerId:model.provider,modelId:model.id,
        ...(effort ? {options:{reasoningLevel:effort}} : {})});
      return selected ? ok(undefined) : fail("模型选择无效");
    }
    case "goals/edit": case "goals/pause": case "goals/resume": case "goals/clear": {
      const ref = fields(args[1]);
      if (args[0]!==sessionId || !mode.goal || ref.id!==mode.goal.id || ref.revision!==mode.goal.revision) return fail("目标已变更");
      const action = msg.action.split("/")[1] as "edit"|"pause"|"resume"|"clear";
      return runtime.modes.adapter.mutateGoal(sessionId,mode.goal,action,string(fields(args[2]).objective));
    }
    case "session/setPlan": {
      const error = await runtime.modes.change("plan",{active:input.active===true},sessionId);
      return error ? fail(error) : ok(undefined);
    }
    case "session/setPermission": {
      const value = string(input.value);
      if (value==="danger-full-access") return fail("请在输入栏的权限菜单中阅读风险提示并确认。");
      return await runtime.modes.adapter.selectPermission(sessionId,value) ? ok(undefined) : fail("无法切换权限");
    }
    case "workspaceFiles/list": case "workspaceFiles/read": case "workspaceFiles/stat":
      return fileRequest(runtime.info.root,msg.action,args);
    default: return fail("未接入该操作");
  }
}


type SlotKind = "team" | "timeline" | "stats" | "tools" | "changes";
type Embedded = {
  mount(element:HTMLElement,kind:SlotKind,onOpenFile?:(path:string)=>void):()=>void;
  dispose():Promise<void>;
};
type PluginHost = {runtime:Runtime;host?:Embedded;audit?:Audit;message:string;saving:boolean;control(plugin?:Plugin):void};
const Plugins = createContext<PluginHost | null>(null);

export function NativeDumpsProvider({runtime,children}:{runtime:Runtime;children:ReactNode}) {
  const [host,setHost]=useState<Embedded>();
  const [audit,setAudit]=useState<Audit>();
  const [message,setMessage]=useState("");
  const [saving,setSaving]=useState(false);
  const portRef=useRef<MessagePort|null>(null);
  function control(plugin?:Plugin){
    if(!portRef.current)return;
    setSaving(true);setMessage("");
    portRef.current.postMessage({scope,type:"control",reset:!plugin,id:plugin?.id,enabled:plugin?.state==="disabled"});
  }
  useEffect(()=>{
    const channel=new MessageChannel(),port=channel.port1,requests=new Map<string,string>();
    portRef.current=port;
    let embedded:Embedded|undefined, disposed=false, queued=0;
    const post=(data:object)=>{if(!disposed)port.postMessage({scope,...data});};
    const publish=()=>{queued=0;post({type:"view",view:snapshot(runtime,requests)});};
    const schedule=()=>{if(!queued&&!disposed)queued=window.setTimeout(publish,70);};
    port.onmessage=event=>{
      const msg=fields(event.data);
      if(msg.scope!==scope||disposed)return;
      if(msg.type==="ready")publish();
      else if(msg.type==="status" && Array.isArray(msg.plugins)&&Array.isArray(msg.unavailable))setAudit(msg as Audit);
      else if(msg.type==="controlResult"){setSaving(false);setMessage(string(msg.message));}
      else if(msg.type==="request" && typeof msg.id==="string")void dispatch(runtime,msg,requests)
        .catch(error=>fail(error instanceof Error?error.message:"插件操作失败"))
        .then(result=>{
          if (["session/open","session/create","plugins/save","session/selectModel","agentPresets/select","agentTeams/setEnabled"].includes(string(msg.action))) {clearTimeout(queued);publish();}
          post({type:"result",id:msg.id,result});
        });
    };
    const path="/assets/dumps/runtime.js";
    void import(/* @vite-ignore */ path).then(module=>{
      if(disposed)return;
      embedded=module.createDumpsRuntime(channel.port2) as Embedded;
      setHost(embedded);publish();
    }).catch(error=>{if(!disposed)setAudit({mounted:false,plugins:[],unavailable:[],error:String(error?.message||error)});});
    const stop=runtime.chat.subscribe(schedule),stopPrefs=runtime.preferences.adapter.subscribe(schedule),projects=runtime.onMessage(schedule);
    return ()=>{disposed=true;clearTimeout(queued);stop();stopPrefs();projects.dispose();portRef.current=null;port.close();disposeTerminals(runtime);
      if(embedded)void embedded.dispose().catch(console.error);else channel.port2.close();};
  },[runtime]);
  return <Plugins.Provider value={{runtime,host,audit,message,saving,control}}>{children}</Plugins.Provider>;
}

const noSubscription=() => () => {};

/** Mount only a registered Dumps slot in the surrounding Gloom panel. */
export function DumpsNativeSlot({kind,className,onOpenFile}:{kind:SlotKind;className?:string;onOpenFile?:(path:string)=>void}){
  const context=useContext(Plugins),ref=useRef<HTMLDivElement>(null),open=useRef(onOpenFile);
  open.current=onOpenFile;
  const host=context?.host;
  const hint=useSyncExternalStore(context?.runtime.chat.subscribe??noSubscription,()=>{
    if(kind!=="team"||!context)return "";
    const {mode,turns}=context.runtime.getView();
    if(mode.teamAvailable===false)return "当前已停用团队插件。";
    if(mode.teamEnabled===false)return "此会话的团队协作已关闭。";
    return turns.some(t=>t.tools?.some(tool=>tool.name==="subagent"))?"":"子代理获派任务后，进度和结果会显示在这里。";
  });
  useEffect(()=>{
    if(!host||!ref.current)return;
    return host.mount(ref.current,kind,path=>open.current?.(path));
  },[host,kind]);
  return <div className={className} data-natsum-dumps-slot={kind} data-testid={"natsum-dumps-slot-"+kind}>
    {hint && <p className="text-sm text-muted-foreground">{hint}</p>}
    {context?.audit?.error && <p role="alert">{context.audit.error}</p>}
    <div ref={ref} className="min-w-0" data-natsum-native-mount={kind}/>
  </div>;
}

export function DumpsPluginInventory() {
  const context=useContext(Plugins);
  const [query,setQuery]=useState("");
  if(!context)return null;
  const {audit,saving,message,control}=context;
  if(!audit)return <p role="status">正在加载插件…</p>;
  if(audit.error)return <p role="alert">{audit.error}</p>;
  const active=audit.plugins.filter(p=>p.state==="active").length;
  return <section className="space-y-2" data-testid="natsum-dumps-plugin-audit">
    <div className="flex items-center justify-between gap-2"><span>{active}/{audit.plugins.length} 已激活</span>
      <Button variant="outline" size="sm" disabled={saving} onClick={()=>control()}>恢复默认插件</Button></div>
    <Input aria-label="查找插件" placeholder="按插件名或状态查找" value={query} onChange={event=>setQuery(event.target.value)} />
    {message&&<p role="alert">{message}</p>}
    {Boolean(audit.inspectProviders?.length)&&<details><summary>客户端检查提供者（{audit.inspectProviders?.length}）</summary>
      {audit.inspectProviders?.map(p=><p key={p.id} className="break-words text-xs">{p.id} · {p.description} · {p.methods.length} 项只读查询</p>)}</details>}
    {audit.unavailable.length>0&&<details><summary>暂无本机服务（{audit.unavailable.length}）</summary><p className="break-words text-xs">{audit.unavailable.join("、")}</p></details>}
    <div className="max-h-[55vh] overflow-auto">{audit.plugins.filter(p=>(p.id+" "+p.state).toLowerCase().includes(query.toLowerCase())).map(p=>
      <div key={p.id} className="flex items-center gap-2 border-b py-2 text-xs"><code className="min-w-0 flex-1 break-all">{p.id}</code>
        <span>{[p.state,...p.missing,...p.dependencies,...p.unavailable,p.error].filter(Boolean).join(" · ")}</span>
        {p.canToggle?<Button variant="ghost" size="sm" disabled={saving} onClick={()=>control(p)}>{p.state==="disabled"?"启用":"停用"}</Button>:<span className="text-muted-foreground">内置依赖</span>}</div>)}</div>
  </section>;
}

