import {LocalUsagePages} from "./natsum-deeksuck-pages.js";
import { ExecutorOptions } from "./natsum-executor-options.js";
import { hasSessionFeature, supportsKernelFeature } from "./natsum-capabilities.js";
import { useYoloModeConfirmation } from "@gloom/ui";
import { NatsumMcpSettings } from "./natsum-mcp.js";
import { useMemo, useState, useSyncExternalStore } from "react";
import { Input } from "../../ui/src/components/ui/input.js";
import { Switch } from "../../ui/src/components/ui/switch.js";
import { Checkbox } from "../../ui/src/components/ui/checkbox.js";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "../../ui/src/components/ui/select.js";
import { DumpsChatSettings, defaultDumpsChatPreferences, type DumpsChatPreferences, DumpsSettingsSurface, createDumpsScopes } from "@natsum/dumps-settings";
import { permissionPresets } from "./natsum-dumps-settings.js";
import { SettingsBadge, SettingsGroupCard, SettingsRow } from "../../ui/src/settings/SettingsPageParts.js";
import { Button } from "../../ui/src/components/ui/button.js";
import type { Runtime } from "./natsum-offline.js";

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
  ["coding","编程任务"], ["office","办公任务"], ["chat", "日常对话"], ["plan", "计划模式"], ["goal", "会话目标"],
  ["file", "所选文件问答"], ["workflow", "工作流步骤"],
] as const;
type Rule = {provider: string; model: string; task: string; executor: string};

function Routing({runtime}: {runtime: Runtime}) {
  const {adapter} = runtime.preferences;
  const preset=useSyncExternalStore(runtime.chat.subscribe,()=>runtime.getView().mode.preset??"standard");
  const state = useSyncExternalStore(adapter.subscribe, adapter.getSnapshot);
  const rules = (state.values.routeRules ?? []) as Rule[];
  const modelKey=(model:{provider:string;id:string})=>JSON.stringify([model.provider,model.id]);
  const selected=runtime.models.getSelection();
  const [modelId, setModelId] = useState(selected ? modelKey(selected) : undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const model = runtime.catalog.find(m => modelKey(m) === modelId) ?? runtime.catalog[0];
  if (!model) return null;
  return <section className="mt-6" data-testid="natsum-routing-rules">
    <h2 className="mb-2 text-ui-lg font-semibold">自动路由</h2>
    <SettingsGroupCard>
      <SettingsRow label="路由偏好" control={<Select value={String(state.values.routingObjective ?? "quality")} onValueChange={value=>void adapter.save({routingObjective:value},state.revision)}>
        <SelectTrigger size="lg" className="w-56 max-w-full truncate sm:w-64"><SelectValue/></SelectTrigger>
        <SelectContent><SelectItem value="quality">质量</SelectItem><SelectItem value="speed">耗时</SelectItem><SelectItem value="tokens">Token 消耗</SelectItem></SelectContent>
      </Select>}/>
      <SettingsRow label="适用模型" description="规则只在自动路由时生效，按工作区保存。手动指定的执行器优先。"
        control={<Select value={modelKey(model)} onValueChange={setModelId} disabled={busy}>
          <SelectTrigger size="lg" className="w-56 max-w-full truncate sm:w-64"><SelectValue/></SelectTrigger>
          <SelectContent>{runtime.catalog.map(m => <SelectItem key={modelKey(m)} value={modelKey(m)}>{m.provider} · {m.name}</SelectItem>)}</SelectContent>
        </Select>}/>
      {tasks.map(([task, label]) => {
        const matches = (r: Rule) => r.model === model.id && r.provider === model.provider && r.task === task;
        const required = task === "plan" ? "planMode" : task === "goal" ? "goals" : task === "workflow" ? "workflow" : undefined;
        const choices = runtime.info.executors?.filter(row => row.ready && (!required || supportsKernelFeature(row,preset,required)));
        if(required&&!choices?.length)return null;
        const prior = rules.find(matches)?.executor;
        const value = prior === "model" || choices?.some(row => row.id === prior) ? prior : "auto";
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
          <SelectTrigger size="lg" className="w-56 max-w-full truncate sm:w-64" data-testid={"route-" + task}><SelectValue/></SelectTrigger>
          <SelectContent>
            <ExecutorOptions executors={choices} autoLabel="自动路由"/>
          </SelectContent>
        </Select>}/>;
      })}
    </SettingsGroupCard>
    <p className="mt-2 text-ui-sm text-muted-foreground">按当前模型和任务匹配规则，优先使用可比较的评测记录。缺少记录时采用初始任务策略。模型自主选择会增加一次模型请求。</p>
    {error && <p role="alert">{error}</p>}
  </section>;
}

const acceleratorLabels: Record<string, string> = {
  dflashEnabled: "DFlash", draftConfigured: "草稿模型", dflashBlockSize: "草稿块",
  dflashVerifyMode: "验证", kvFormat: "KV", configuredConcurrency: "并发",
  mtpEnabled: "MTP", mtpDepth: "MTP 深度", splashMemoryGB: "Splash 内存上限 (GB)",
};
export const engineName = (name?: string) => name?.toLowerCase() === "splash" ? "Splash" : name || "oMLX";
export const formatTokens = (n: number) => n % 1048576 === 0 ? n / 1048576 + "M" : n % 1024 === 0 ? n / 1024 + "K" : n.toLocaleString();

export function LocalModels({runtime}: {runtime: Runtime}) {
  const state=useSyncExternalStore(runtime.chat.subscribe,runtime.getCatalogState);
  const selection=useSyncExternalStore(runtime.chat.subscribe,()=>JSON.stringify(runtime.models.getSelection()));
  const current=selection ? JSON.parse(selection) : null;
  return <div data-testid="natsum-local-models"><SettingsGroupCard>
      <SettingsRow label="模型目录" description={state.error ? (runtime.catalog.length?"上次刷新失败，保留已有目录。":"模型目录暂不可用。")+state.error
          : !state.loading&&!runtime.catalog.length?"暂无模型。请检查 oMLX 或登录 DeekSuck。":undefined}
        control={<Button variant="outline" disabled={state.loading}
          onClick={()=>void runtime.refreshModels().catch(()=>{})}>{state.loading?"刷新中…":"刷新模型"}</Button>}/>
      {runtime.catalog.map(m => {
        const acceleration = Object.entries(m.acceleration ?? {}).filter(([key]) => acceleratorLabels[key])
          .map(([key, value]) => acceleratorLabels[key] + " " + (value === true ? "开" : value === false ? "关" : value));
        const active=current?.id===m.id && current.provider===m.provider;
        const local=m.provider==="oMLX";
        return <SettingsRow key={JSON.stringify([m.provider,m.id])} label={m.name}
          description={[local?engineName(m.engine):m.provider, m.contextWindow && "上下文 " + formatTokens(m.contextWindow),
            m.maxOutputTokens && "单次输出 " + formatTokens(m.maxOutputTokens), ...acceleration].filter(Boolean).join(" · ")}
          detail={m.name!==m.id?<span className="break-all text-ui-sm text-muted-foreground">{m.id}</span>:undefined}
          control={<SettingsBadge>{active&&m.loaded?"当前模型":m.loaded?(local?"已驻留":"可用"):m.loading?"加载中":local?"未驻留":"不可用"}</SettingsBadge>}/>;
      })}
    </SettingsGroupCard>
    <Routing runtime={runtime}/>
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

/** 数字型工作区设置：本地编辑、失焦提交，外部 revision 变化时用 key 重置。 */
function NumberSetting({value, min, max, testId, onCommit}: {
  value: number; min: number; max: number; testId: string; onCommit(next: number): void;
}) {
  return <Input type="number" min={min} max={max} className="w-32" key={value} defaultValue={String(value)} data-testid={testId}
    onBlur={event => {
      const next = Number(event.target.value);
      if (Number.isInteger(next) && next >= min && next <= max && next !== value) onCommit(next);
    }}/>;
}

/**
 * 「行为与工具」宿主面板（原生 UI 版，task-5）：默认权限与自主工具并发原先是
 * Dumps 表单控件（DumpsPermissionDefaults + DumpsSettingsSurface agentLoop），
 * 现按原生 SettingsGroupCard/SettingsRow 重建。写入的工作区设置键不变
 * （defaultPermission / maxParallelToolCalls），与原 Dumps 控制器同口径。
 */
function AgentBehaviorSettings({runtime}: {runtime: Runtime}) {
  const {adapter} = runtime.preferences;
  const state = useSyncExternalStore(adapter.subscribe, adapter.getSnapshot);
  const [error, setError] = useState("");
  const limits = runtime.info.agentTools;
  const permission = typeof state.values.defaultPermission === "string" ? state.values.defaultPermission : "workspace-write";
  const permissions=permissionPresets.filter(value=>hasSessionFeature(runtime.info,"auto","standard",value));
  const confirmMode=useYoloModeConfirmation(runtime,permission==="danger-full-access"?"yolo":permission);
  const parallel = typeof state.values.maxParallelToolCalls === "number" ? state.values.maxParallelToolCalls : 10;
  const save = async (patch: Record<string, unknown>) => {
    setError("");
    try {
      // revision 冲突时不盲写：提示后由 useSyncExternalStore 刷新出最新值再改。
      if (!await adapter.save(patch, state.revision)) setError("设置已在其他窗口更改，请重新选择");
    } catch { setError("未能保存设置"); }
  };
  return <div data-testid="natsum-agent-behavior-settings">
    <SettingsGroupCard>
      <SettingsRow label="默认权限" description="新会话启动时使用的权限级别；会话中仍可按需调整。"
        control={<Select value={permission} onValueChange={value => {
          if(value&&value!==permission&&permissions.some(id=>id===value))
            confirmMode(value==="danger-full-access"?"yolo":value,()=>void save({defaultPermission:value}));
        }}>
          <SelectTrigger size="lg" className="w-56 max-w-full truncate sm:w-64" data-testid="natsum-default-permission"><SelectValue/></SelectTrigger>
          <SelectContent>
            {permissions.map(value => <SelectItem key={value} value={value}>
              {value === "read-only" ? "只读" : value === "workspace-write" ? "工作区写入" : "完全访问"}
            </SelectItem>)}
          </SelectContent>
        </Select>}/>
      <SettingsRow label="并行工具调用" description="智能体每步最多并行执行的独立读取工具数量；写入按顺序执行。"
        control={<NumberSetting value={parallel} min={1} max={64} testId="natsum-max-parallel-tools"
          onCommit={next => void save({maxParallelToolCalls: next})}/>}/>
    </SettingsGroupCard>
    <p className="mt-2 text-ui-sm text-muted-foreground">
      {limits ? "每个代理最多 " + limits.maxSteps + " 步，整组共 " + limits.maxTotalSteps + " 步。设置保存在当前工作区；子代理只能读取，不能代为批准写入。"
        : "设置保存在当前工作区。自主工具使用这些并发与模型设置。"}
    </p>
    {error && <p role="alert" className="mt-2 text-ui-sm text-destructive">{error}</p>}
  </div>;
}

/**
 * 子智能体协作限制＋模型限定（原生 UI 版，task-5/task-8）：替代 Dumps SubagentLimits 表单。
 * maxActiveSubagents/maxDepth/subagentModelSelection 系列（Enabled/AllowedModels/DefaultModel）
 * 写同一组工作区设置键，backend/natsum-service/agents.py 的 teams 运行时按这些键派生子代理；
 * 下方由 NatsumSettingsSlot 追加渲染原生 SubagentsSection，负责智能体清单与启停管理。
 */
type ModelRoute = {provider: string; model: string};
const isModelRoute = (value: unknown): value is ModelRoute => {
  if (!value || typeof value !== "object") return false;
  const item = value as Record<string, unknown>;
  return typeof item.provider === "string" && item.provider.length > 0
    && typeof item.model === "string" && item.model.length > 0;
};
const routeKey = (route: ModelRoute) => route.provider + "\u0000" + route.model;

function SubagentLimitsSettings({runtime}: {runtime: Runtime}) {
  const {adapter} = runtime.preferences;
  const state = useSyncExternalStore(adapter.subscribe, adapter.getSnapshot);
  const [error, setError] = useState("");
  const limits = runtime.info.agentTools;
  const active = typeof state.values.maxActiveSubagents === "number" ? state.values.maxActiveSubagents : 8;
  const depth = typeof state.values.maxDepth === "number" ? state.values.maxDepth : 1;
  const selectionEnabled = state.values.subagentModelSelectionEnabled === true;
  // 只接受后端校验同形的 {provider, model} 路由；畸形数据当作未配置。
  const allowed = useMemo(() => (Array.isArray(state.values.subagentAllowedModels)
    ? state.values.subagentAllowedModels.filter(isModelRoute) : []) as ModelRoute[], [state.values.subagentAllowedModels]);
  const allowedKeys = useMemo(() => new Set(allowed.map(routeKey)), [allowed]);
  // 先落局部常量再判定：嵌套属性路径上的类型谓词 narrowing 在后续调用后可能失效。
  const savedDefault = state.values.subagentDefaultModel;
  const defaultRoute = isModelRoute(savedDefault) && allowedKeys.has(routeKey(savedDefault))
    ? savedDefault : allowed[0];
  // 子代理模型必须已驻留（agents.py 对未驻留模型报「子代理模型未驻留」）。
  const models = runtime.catalog.filter(item => item.loaded);
  const save = async (patch: Record<string, unknown>) => {
    setError("");
    try {
      if (!await adapter.save(patch, state.revision)) setError("设置已在其他窗口更改，请重新选择");
    } catch { setError("未能保存设置"); }
  };
  const setAllowed = (route: ModelRoute, checked: boolean) => {
    const key = routeKey(route);
    const next = checked ? [...allowed, route] : allowed.filter(item => routeKey(item) !== key);
    const patch: Record<string, unknown> = {subagentAllowedModels: next};
    // 默认模型被移出允许清单时一并清空，避免残留失效路由。
    if (defaultRoute && !next.some(item => routeKey(item) === routeKey(defaultRoute))) patch.subagentDefaultModel = null;
    void save(patch);
  };
  return <div data-testid="natsum-subagent-limits" className="space-y-3">
    <SettingsGroupCard>
      <SettingsRow label="活跃子智能体上限" description="每轮协作任务中可同时派出的子智能体数量。"
        control={<NumberSetting value={active} min={1} max={64} testId="natsum-max-active-subagents"
          onCommit={next => void save({maxActiveSubagents: next})}/>}/>
      <SettingsRow label="嵌套深度上限" description="子智能体再派出子智能体的最大嵌套层数。"
        control={<NumberSetting value={depth} min={0} max={8} testId="natsum-max-subagent-depth"
          onCommit={next => void save({maxDepth: next})}/>}/>
      <SettingsRow label="子智能体模型限定" description="开启后子代理只能使用下方勾选的已驻留模型；关闭时沿用主会话模型。"
        control={<Switch aria-label="子智能体模型限定" checked={selectionEnabled}
          onCheckedChange={checked => {
            // 后端在启用且清单为空时会取 routes[0] 失败；空清单时先提示再阻断。
            if (checked && allowed.length === 0) { setError("请先勾选至少一个允许模型"); return; }
            void save({subagentModelSelectionEnabled: checked});
          }}/>}/>
    </SettingsGroupCard>
    {selectionEnabled && <SettingsGroupCard>
      {models.length === 0 && <p className="px-4 py-3 text-ui-sm text-foreground-subtle">没有已驻留的模型；先在模型设置中加载或连接模型服务。</p>}
      {models.map(item => {
        const route: ModelRoute = {provider: item.provider, model: item.id};
        return <SettingsRow key={routeKey(route)} label={item.name} description={item.provider + " · " + item.id}
          control={<Checkbox aria-label={"允许 " + item.name} checked={allowedKeys.has(routeKey(route))}
            onCheckedChange={checked => setAllowed(route, checked === true)}/>}/>;
      })}
      {allowed.length > 1 && <SettingsRow label="默认子代理模型" description="子任务未指定模型时使用；仍需在允许清单内。"
        control={<Select value={defaultRoute ? routeKey(defaultRoute) : undefined}
          onValueChange={value => {
            const route = allowed.find(item => routeKey(item) === value);
            if (route) void save({subagentDefaultModel: route});
          }}>
          <SelectTrigger size="lg" className="w-72" data-testid="natsum-subagent-default-model"><SelectValue/></SelectTrigger>
          <SelectContent>
            {allowed.map(item => <SelectItem key={routeKey(item)} value={routeKey(item)}>{item.provider} · {item.model}</SelectItem>)}
          </SelectContent>
        </Select>}/>}
    </SettingsGroupCard>}
    <p className="text-ui-sm text-muted-foreground">
      {limits ? "当前内核每轮最多派出 " + limits.maxChildren + " 名子代理，嵌套上限 " + limits.maxDepth + " 层。子代理只能读取，不能代为批准写入。"
        : "设置保存在当前工作区。子代理只能读取，不能代为批准写入。"}
    </p>
    {error && <p role="alert" className="text-ui-sm text-destructive">{error}</p>}
  </div>;
}

export function settingsFor(runtime: Runtime, section: string) {
  switch (section) {
    case "usage": return <LocalUsagePages/>;
    case "mcp": return <NatsumMcpSettings/>;
    case "general": return <><ChatPreferences runtime={runtime}/><DumpsPreferences runtime={runtime} section="shell"/></>;
    // 模型设置不再由宿主单独注入面板：LocalModels 作为 NatsumIntegration.localModelProviders
    // 内嵌进原生 ModelProviderSection，供应商与模型配置合成同一个组件（task-5）。
    // 插件分区回原生 PluginsSection：pluginManagement 经 featureMethods 服务桥接通。
    // 子智能体分区只补协作限制行，原生 SubagentsSection 在其下渲染（slot 为追加式）。
    case "agentBehavior": return <AgentBehaviorSettings runtime={runtime}/>;
    case "subagents": return <SubagentLimitsSettings runtime={runtime}/>;
    default: return null;
  }
}
