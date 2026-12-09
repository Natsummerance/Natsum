import { ExecutorOptions } from "./natsum-executor-options.js";
import { DumpsPluginInventory } from "./natsum-native-dumps-host.js";
import { SharedPermissionDefaults } from "./natsum-permission-defaults.js";
import { NatsumMcpSettings } from "./natsum-mcp.js";
import { useMemo, useState, useSyncExternalStore } from "react";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "../../ui/src/components/ui/select.js";
import { DumpsChatSettings, defaultDumpsChatPreferences, type DumpsChatPreferences, DumpsSettingsSurface, createDumpsScopes } from "@natsum/dumps-settings";
import { DumpsPluginManager } from "@natsum/dumps-manager";
import { SettingsBadge, SettingsGroupCard, SettingsRow } from "../../ui/src/settings/SettingsPageParts.js";
import { Button } from "../../ui/src/components/ui/button.js";
import { enabledPlugins, pluginIds } from "./natsum-preferences.js";
import type { Runtime } from "./natsum-offline.js";

const descriptions = {
  "ui-sidebar-files": ["工作区文件", "浏览授权目录、预览和引用文本"],
  "ui-sidebar-terminal": ["只读终端", "在当前授权目录查看文件和运行只读命令"],
  "ui-trajectory": ["运行轨迹", "按顺序、耗时、时间或实际时间查看当前会话"],
  "ui-plan": ["计划模式", "让当前会话只输出分步方案"],
  "ui-goal": ["会话目标", "编辑、暂停或恢复本会话的目标"],
  "ui-permission-presets": ["权限预设", "限制自主读取、添加文件、子代理、修改和 MCP 执行权限"],
};

export function chatPreferences(values: Record<string, unknown>): DumpsChatPreferences {
  const result = {...defaultDumpsChatPreferences};
  for (const key of Object.keys(result)) {
    if (typeof values[key] === "string") Object.assign(result, {[key]: values[key]});
  }
  return result;
}

function ChatPreferences({runtime}: {runtime: Runtime}) {
  const {adapter} = runtime.preferences;
  const state = useSyncExternalStore(adapter.subscribe, adapter.getSnapshot);
  const [error, setError] = useState("");
  return <div className="natsum-dumps-theme mb-6">
    <DumpsChatSettings value={chatPreferences(state.values)} onChange={async patch => {
      setError("");
      try {
        if (!await adapter.save(patch, state.revision)) setError("偏好已在其他窗口更改，请重新选择");
      } catch { setError("未能保存对话显示偏好"); }
    }}/>
    {error && <p role="alert">{error}</p>}
  </div>;
}

const tasks = [
  ["chat", "日常对话"], ["plan", "计划模式"], ["goal", "会话目标"],
  ["file", "所选文件问答"], ["workflow", "工作流步骤"],
] as const;
type Rule = {provider: string; model: string; task: string; executor: string};

function Routing({runtime}: {runtime: Runtime}) {
  const {adapter} = runtime.preferences;
  const state = useSyncExternalStore(adapter.subscribe, adapter.getSnapshot);
  const rules = (state.values.routeRules ?? []) as Rule[];
  const [modelId, setModelId] = useState(runtime.models.getSelection()?.id);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const model = runtime.catalog.find(m => m.id === modelId) ?? runtime.catalog[0];
  if (!model) return null;
  return <section className="mt-6" data-testid="natsum-routing-rules">
    <h2 className="mb-2 text-ui-lg font-semibold">自动路由</h2>
    <SettingsGroupCard>
      <SettingsRow label="适用模型" description="规则只在自动路由时生效，按工作区保存。手动指定的执行器优先。"
        control={<Select value={model.id} onValueChange={setModelId} disabled={busy}>
          <SelectTrigger size="lg" className="w-64"><SelectValue/></SelectTrigger>
          <SelectContent>{runtime.catalog.map(m => <SelectItem key={m.id} value={m.id}>{m.name}</SelectItem>)}</SelectContent>
        </Select>}/>
      {tasks.map(([task, label]) => {
        const matches = (r: Rule) => r.model === model.id && r.provider === model.provider && r.task === task;
        const value = rules.find(matches)?.executor ?? "auto";
        return <SettingsRow key={task} label={label} control={<Select value={value} disabled={busy}
          onValueChange={async executor => {
            const next = rules.filter(r => !matches(r));
            if (executor !== "auto") next.push({model: model.id, provider: model.provider, task, executor});
            setBusy(true);
            setError("");
            try {
              if (!await adapter.save({routeRules: next}, state.revision)) setError("规则已在其他窗口更改，请重新选择");
            } catch { setError("未能保存路由设置"); }
            finally { setBusy(false); }
          }}>
          <SelectTrigger size="lg" className="w-64" data-testid={"route-" + task}><SelectValue/></SelectTrigger>
          <SelectContent>
            <ExecutorOptions executors={runtime.info.executors} autoLabel={"默认 · " + (task === "plan" || task === "goal" ? "优先 Pi" : "优先 oMLX 直连")}/>
          </SelectContent>
        </Select>}/>;
      })}
    </SettingsGroupCard>
    <p className="mt-2 text-ui-sm text-muted-foreground">多个条件同时满足时，依次采用工作流、计划、目标、文件、日常对话规则。指定执行器不可用时会暂停发送。</p>
    {error && <p role="alert">{error}</p>}
  </section>;
}

function Plugins({runtime}: {runtime: Runtime}) {
  const adapter = runtime.preferences.adapter;
  const state = useSyncExternalStore(adapter.subscribe, adapter.getSnapshot);
  const enabled = enabledPlugins(state);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const plugins = pluginIds.filter(id => id !== "ui-sidebar-terminal" || runtime.info.terminalEnabled).map(id => ({
    id, name: descriptions[id][0]!, description: descriptions[id][1]!, enabled: enabled[id], busy: busy === id, canToggle: !busy, phase: runtime.preferences.phases.active(id) ? "active" : null,
  }));
  return <div className="natsum-dumps-theme" data-testid="natsum-plugin-manager">
    <DumpsPluginManager plugins={plugins} onSetEnabled={async (id, value) => {
      if (busy) return false;
      setBusy(id);
      setError("");
      try {
        if (!await adapter.save({["plugin." + id]: value}, state.revision)) throw new Error("偏好已更新，请重新确认");
        if (!value && (id === "ui-sidebar-files" || id === "ui-permission-presets")) runtime.attach();
        const mode = runtime.modes.adapter.getSnapshot();
        if (mode.connected && !mode.locked) await runtime.modes.bind(mode.sessionId);
        return true;
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : "插件设置保存失败");
        return false;
      } finally { setBusy(""); }
    }}/>
    <DumpsPluginInventory/>
    {error && <p role="alert">{error}</p>}
  </div>;
}

const acceleratorLabels: Record<string, string> = {
  dflashEnabled: "DFlash", draftConfigured: "草稿模型", dflashBlockSize: "草稿块",
  dflashVerifyMode: "验证", kvFormat: "KV", configuredConcurrency: "并发",
  mtpEnabled: "MTP", mtpDepth: "MTP 深度", splashMemoryGB: "Splash 内存上限 (GB)",
};
export const engineName = (name?: string) => name?.toLowerCase() === "splash" ? "Splash" : name || "oMLX";
export const formatTokens = (n: number) => n % 1048576 === 0 ? n / 1048576 + "M" : n % 1024 === 0 ? n / 1024 + "K" : n.toLocaleString();

export function LocalModels({runtime}: {runtime: Runtime}) {
  useSyncExternalStore(runtime.chat.subscribe, runtime.getView);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return <div data-testid="natsum-local-models">
    <SettingsGroupCard>
      <SettingsRow label="oMLX · 本机模型" description="读取实时驻留状态和引擎配置。切换模型不会自动加载权重。"
        control={<Button variant="outline" disabled={busy} onClick={async () => {
          setBusy(true);
          try { await runtime.refreshModels(); setError(""); }
          catch { setError("暂时无法读取 oMLX 服务状态"); }
          finally { setBusy(false); }
        }}>{busy ? "读取中…" : "刷新模型"}</Button>}/>
      {runtime.catalog.map(m => {
        const acceleration = Object.entries(m.acceleration ?? {}).filter(([key]) => acceleratorLabels[key])
          .map(([key, value]) => acceleratorLabels[key] + " " + (value === true ? "开" : value === false ? "关" : value));
        return <SettingsRow key={m.id} label={m.name}
          description={[engineName(m.engine), m.contextWindow && "上下文 " + formatTokens(m.contextWindow),
            m.maxOutputTokens && "单次输出 " + formatTokens(m.maxOutputTokens), ...acceleration].filter(Boolean).join(" · ")}
          detail={<span className="text-ui-sm text-muted-foreground">{m.id}　{m.efforts.join(" / ")}</span>}
          control={<SettingsBadge>{m.loaded ? "已驻留" : m.loading ? "加载中" : "未驻留"}</SettingsBadge>}/>;
      })}
    </SettingsGroupCard>
    <Routing runtime={runtime}/>
    {error && <p role="alert">{error}</p>}
  </div>;
}

function DumpsPreferences({runtime, section}: {runtime: Runtime; section: "shell" | "agentLoop" | "subagentLimits"}) {
  const scopes = useMemo(() => createDumpsScopes(runtime.preferences.adapter), [runtime]);
  const limits = runtime.info.agentTools;
  return <div className="natsum-dumps-theme" data-testid={"natsum-settings-" + section}>
    <p className="mb-3 text-ui-base text-foreground-subtle">设置保存在当前工作区。自主工具使用这些并发、超时与模型设置。子代理只能读取，不能代为批准写入。</p>
    {limits && <p className="mb-3 text-ui-sm text-muted-foreground">{section === "subagentLimits"
      ? "每轮最多派出 " + limits.maxChildren + " 名子代理，嵌套上限 " + limits.maxDepth + " 层。"
      : section === "agentLoop" ? "每个代理最多 " + limits.maxSteps + " 步，整组共 " + limits.maxTotalSteps + " 步。独立读取最多并行 10 项，写入按顺序执行。"
      : "模型使用只读终端，超时上限 600 秒，单次最多返回 128 KiB。"}</p>}
    <DumpsSettingsSurface scopes={scopes} section={section} models={runtime.catalog}/>
  </div>;
}
export function settingsFor(runtime: Runtime, section: string) {
  switch (section) {
    case "mcp": return <NatsumMcpSettings/>;
    case "plugin": return <Plugins runtime={runtime}/>;
    case "modelProvider": return <LocalModels runtime={runtime}/>;
    case "general": return <><ChatPreferences runtime={runtime}/><DumpsPreferences runtime={runtime} section="shell"/></>;
    case "agentBehavior": return <><SharedPermissionDefaults runtime={runtime}/><DumpsPreferences runtime={runtime} section="agentLoop"/></>;
    case "subagents": return <DumpsPreferences runtime={runtime} section="subagentLimits"/>;
    default: return null;
  }
}
