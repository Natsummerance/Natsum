import { useCallback, useEffect, useRef, useState, type ComponentProps } from "react";
import { Button } from "../../ui/src/components/ui/button.js";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "../../ui/src/components/ui/dialog.js";
import { McpServerList } from "../../ui/src/settings/McpServerList.js";
import { webProviderDirectory, type NativeWebStatus } from "./natsum-web-providers.js";
import {natsumPath,natsumCredentials,localValue} from "./natsum-chat.js";
import {workspaceHeaders} from "./natsum-workspace.js";
import { SettingsGroupCard, SettingsRow } from "../../ui/src/settings/SettingsPageParts.js";
import { SettingsResourceGroupHeader } from "../../ui/src/settings/SettingsResourceGroup.js";

interface Tool {
  name: string;
  originalName: string;
  description: string;
  inputSchema: Record<string, unknown>;
}
interface Server {
  id: string;
  transport: "stdio" | "http";
  display: string;
  digest: string;
  allowedTools: string[] | null;
  timeoutMs: number;
  enabled: boolean;
  tools: Tool[];
}
type Snapshot = { servers: Server[]; configError?: string; nativeWeb?:NativeWebStatus };
type Action = "status" | "enable" | "disable" | "refresh";
type GloomServer = ComponentProps<typeof McpServerList>["servers"][number];
const example = JSON.stringify({
  mcpServers: { local: { type: "http", url: "http://127.0.0.1:8765/mcp", timeoutMs: 30000 } },
}, null, 2);

async function command(op: Action, item: Server | undefined, signal: AbortSignal): Promise<Snapshot> {
  const response = await fetch(natsumPath("/natsum-files/v1/natsum/mcp"), {
    method: "POST", credentials: natsumCredentials(), cache: "no-store", redirect: "error",
    headers: { "Content-Type": "application/json", ...workspaceHeaders(), "X-Natsum-Intent": "1" },
    body: JSON.stringify(item ? { op, server: item.id, digest: item.digest } : { op }),
    signal: AbortSignal.any([signal, AbortSignal.timeout(20000)]),
  });
  const result = await response.json();
  if (!response.ok || !Array.isArray(result.value?.servers)) {
    throw new Error(result.error?.message || "MCP 服务没有返回有效的目录");
  }
  return result.value;
}

function ToolList({ item, busy, refresh }: { item: Server; busy: boolean; refresh(): void }) {
  return <section className="space-y-2" data-testid={"natsum-mcp-tools-" + item.id}>
    <SettingsResourceGroupHeader title={item.id + " · 可调用工具"} count={item.tools.length}
      actions={<Button variant="ghost" size="sm" disabled={busy}
        data-testid={"natsum-mcp-refresh-" + item.id} onClick={refresh}>刷新工具</Button>}/>
    <SettingsGroupCard>
      {item.tools.length === 0 && <p className="px-4 py-3 text-ui-sm text-foreground-subtle">此服务未公开可用于对话的工具。</p>}
      {item.tools.map(tool => <details key={tool.name} className="border-t border-border px-4 py-3 first:border-t-0" data-mcp-tool={tool.name}>
        <summary className="cursor-pointer break-words text-ui-base font-medium text-foreground">{tool.originalName}</summary>
        <div className="mt-2 space-y-2 text-ui-sm text-foreground-subtle">
          <code className="break-all">{tool.name}</code>
          <p className="whitespace-pre-wrap break-words">{tool.description}</p>
          <pre className="max-h-52 overflow-auto rounded-lg bg-surface p-3">{JSON.stringify(tool.inputSchema, null, 2)}</pre>
        </div>
      </details>)}
    </SettingsGroupCard>
  </section>;
}

export function NatsumMcpSettings() {
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [pending, setPending] = useState<{ op: Action; id?: string }>();
  const [review, setReview] = useState<Server>();
  const [error, setError] = useState("");
  const active = useRef<AbortController | undefined>(undefined);
  const run = useCallback(async (op: Action, server?: Server) => {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setPending({op, id: server?.id});
    setError("");
    try {
      const result = await command(op, server, controller.signal);
      if (!controller.signal.aborted) setSnapshot(previous=>({...result,nativeWeb:result.nativeWeb??previous?.nativeWeb}));
    } catch (reason) {
      if (controller.signal.aborted) return;
      setError(reason instanceof Error && reason.name !== "TimeoutError" ? reason.message : "操作状态未确认，请刷新服务列表");
      // Read the authoritative snapshot after an interrupted action. Never repeat the action itself.
      if (op !== "status") {
        const latest = await command("status", undefined, controller.signal).catch(() => undefined);
        if (!controller.signal.aborted) setSnapshot(latest);
      } else setSnapshot(undefined);
    } finally {
      if (active.current === controller) {
        active.current = undefined;
        setPending(undefined);
      }
    }
  }, []);
  useEffect(() => {
    void run("status");
    return () => { active.current?.abort(); active.current = undefined; };
  }, [run]);

  const servers = (snapshot?.servers??[]).filter(item=>item.id!=="natsum-demo"||item.enabled);
  const openConfig=async()=>{
    setError("");
    try{await localValue("mcp",{op:"openConfig"});}
    catch(reason){setError(reason instanceof Error?reason.message:"无法打开 MCP 配置");}
  };
  useEffect(()=>{
    const refresh=()=>void run("status");
    window.addEventListener("focus",refresh);
    return ()=>window.removeEventListener("focus",refresh);
  },[run]);
  const web = snapshot && (!snapshot.configError||snapshot.nativeWeb?.installed) ? webProviderDirectory(snapshot) : undefined;
  const lookup = (id: string) => servers.find(s => s.id === id);
  const rows = servers.map((item): GloomServer => ({
    id: item.id, name: item.id, enabled: item.enabled, config: {type: item.transport},
    scope: "workspace", source: "mcp",
    status: pending?.id === item.id && pending?.op === "enable" ? "connecting" : item.enabled ? "connected" : "disconnected",
    ...(item.enabled ? {toolCount: item.tools.length} : {}),
  }));
  function toggle(id: string, enabled: boolean) {
    const item = lookup(id);
    if (!item || pending) return;
    if (enabled && id !== "natsum-demo") setReview(item);
    else void run(enabled ? "enable" : "disable", item);
  }

  return <section className="mb-6 space-y-5" data-testid="natsum-mcp-settings" aria-busy={Boolean(pending)}>
    <div className="space-y-2">
      <SettingsResourceGroupHeader title="本机 MCP 服务" count={servers.length}
        actions={<div className="flex items-center gap-2">
          {servers.length>0&&window.__NATSUM_POCKET__!==true&&<Button variant="outline" size="sm" onClick={()=>void openConfig()}>编辑配置</Button>}
          <Button variant="outline" size="sm" onClick={()=>void run("status")} disabled={Boolean(pending)} data-testid="natsum-mcp-reload">刷新</Button>
        </div>}/>
      {error && <p role="alert" className="text-ui-sm text-destructive">{error}</p>}
      {snapshot?.configError && <p role="alert" className="text-ui-sm text-destructive">{snapshot.configError}</p>}
      {pending && <p role="status" className="text-ui-sm text-foreground-subtle">
        {pending.op === "status" ? "正在读取本机配置…" : "正在更新 " + pending.id + "…"}
      </p>}
      {snapshot && <div inert={Boolean(pending)}>
        {window.__NATSUM_POCKET__===true&&!rows.length?<p className="text-ui-sm text-foreground-subtle">请在桌面端添加 MCP 服务。</p>:
        <McpServerList servers={rows} onCreate={()=>void openConfig()} onEdit={s => setReview(lookup(s.id))}
          onToggle={toggle} emptyTitle="暂无服务" emptyDescription="在本机配置中添加服务，保存后返回即可刷新。"/>}
      </div>}
    </div>
    {web && <section className="space-y-2" data-testid="natsum-web-directory">
      <SettingsResourceGroupHeader title="网页工具" count={new Set([...web.search,...web.fetch].map(p=>p.id)).size}/>
      {snapshot?.nativeWeb?.installed&&<p className="text-ui-sm leading-5 text-foreground-subtle" data-testid="natsum-native-web-status">
        {snapshot.nativeWeb.actors.some(actor=>actor.connected)?"内置 Pi 网页工具已连接。":"内置 Pi 网页工具已安装，按需可用，使用时自动连接。"}
      </p>}
      <SettingsGroupCard>
        <SettingsRow label="搜索网页" control={web.search.map(p=>p.title).join("、") || "尚未启用"}/>
        <SettingsRow label="读取网页" control={web.fetch.map(p=>p.title).join("、") || "尚未启用"}/>
      </SettingsGroupCard>
    </section>}
    {servers.filter(item => item.enabled).map(item => <ToolList key={item.id} item={item}
      busy={Boolean(pending)} refresh={() => void run("refresh", item)}/>)}
    <details className="rounded-xl border border-border px-4 py-3 text-ui-sm text-foreground-subtle">
      <summary className="cursor-pointer text-ui-base font-medium text-foreground">添加本机服务</summary>
      <div className="mt-3 space-y-2 leading-5">
        <p>在工作区的 <code>.natsum/mcp.json</code> 中配置已审核的服务，或启动时用 <code>--mcp-config</code> 指定独立文件。保存后点击「刷新服务列表」。</p>
        <pre className="overflow-auto rounded-lg bg-surface p-3">{example}</pre>
        <p>请换成本机服务的回环地址。使用 stdio 时把 type 改为 stdio，去掉 url，填入可执行文件的绝对路径 command 和参数数组 args。可通过 tools 数组限定原始工具名。请勿在参数里填写密钥。</p>
      </div>
    </details>
    <Dialog open={Boolean(review)} onOpenChange={open => { if (!open) setReview(undefined); }}>
      {review && <DialogContent className="max-h-[82dvh] overflow-auto">
        <DialogHeader>
          <DialogTitle className="break-all pr-6">{review.id}</DialogTitle>
          <DialogDescription>{review.enabled ? "停用后，此服务的工具将不可用。" : review.transport === "stdio"
            ? "此程序将在工作区运行，可访问本机文件。"
            : "连接本机服务并读取工具列表。"}</DialogDescription>
        </DialogHeader>
        <div className="min-w-0 space-y-3 text-ui-sm">
          <pre className="whitespace-pre-wrap break-all rounded-lg bg-surface p-3">{review.display}</pre>
          <p>{review.transport} · 超时 {review.timeoutMs / 1000} 秒 · {review.allowedTools === null
            ? "允许服务公开的对话工具" : review.allowedTools.join("、") || "不公开工具"}</p>
          <details className="text-foreground-subtle">
            <summary className="cursor-pointer">SHA-256</summary>
            <code className="mt-1 block break-all select-text">{review.digest}</code>
          </details>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setReview(undefined)}>取消</Button>
          <Button data-testid="natsum-mcp-confirm" disabled={Boolean(pending)} onClick={() => {
            setReview(undefined);
            void run(review.enabled ? "disable" : "enable", review);
          }}>{review.enabled ? "停用" : "启用"}</Button>
        </DialogFooter>
      </DialogContent>}
    </Dialog>
  </section>;
}
