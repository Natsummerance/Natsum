import {localAccountServices} from "./natsum-local-services.js";
import {withNatsumShareImportPlatform,completeNatsumShareImport} from "./natsum-share-import.js";
import {localFeatureServices} from "./natsum-local-features.js";
import {kernelCapability,kernelCapabilityAny} from "./natsum-capabilities.js";
import {updateSettingsAndRefreshSnapshot} from "../../ui/src/hooks/useSettingService.js";
import {NatsumWorkflowPanel} from "./natsum-workflow-panel.js";
import { GoalIcon, LightbulbIcon, Workflow } from "lucide-react";
import { SessionControls, SessionInline, type InlineTool } from "./natsum-session-controls.js";
import { AgentPermission } from "./natsum-agent-controls.js";
import "core-js/stable/array/to-sorted";
import "core-js/stable/array/to-reversed";
import "core-js/stable/object/group-by";
import { useCallback, useSyncExternalStore, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import type {IPlatformService,WebRemoteControlWorkspaceListResult,WebRemoteControlWorkspaceSwitchOptions} from "@gloom/shared";
import { AppErrorBoundary, GloomIntlProvider, Root } from "@gloom/ui";
import { DumpsWorkspaceTree } from "@natsum/dumps-workspace";
import { NatsumIntegration } from "../../ui/src/NatsumIntegration.js";
import { DumpsComposerStats, UsagePill, dumpsStatsTranslate } from "@natsum/dumps-performance";
import { AccountDialog } from "./natsum-account.js";
import type { DeekSuckUser } from "./natsum-account.js";
import { NativeDumpsProvider, DumpsNativeSlot } from "./natsum-native-dumps-host.js";
import { WorkspaceTerminal } from "./natsum-plugins.js";
import { createPreferences, type Preferences } from "./natsum-preferences.js";
import { getDumpsPresentationPolicy } from "@natsum/dumps-settings";
import { LocalModels, chatPreferences, settingsFor } from "./natsum-settings.js";
import { createCcSwitchService } from "./natsum-cc-switch.js";
import { createWebPlatform } from "./platform/index.js";
import { createNatsumOfflineServices, NatsumDisconnectedError } from "./natsum-offline-services.js";
import { fileService, getWorkspaceInfo, subscribeFileServiceDisconnect, type WorkspaceInfo } from "./natsum-files.js";
import { createNatsumModelService, type NatsumModel } from "./natsum-model-service.js";
import { createChat, localValue, requestLocal } from "./natsum-chat.js";
import {workspaceNavigationUrl} from "./natsum-workspace.js";
import {toast} from "../../ui/src/components/ui/toast.js";
import {createNatsumServiceBridge} from "./natsum-service-channel.js";
import {createNatsumFullServiceProxy} from "./natsum-full-service-proxy.js";
import {createNatsumNativePlatform} from "./natsum-native-platform.js";
import { NatsumConversation } from "../../ui/src/v4/NatsumConversation.js";
import "./styles.css";
import "./natsum-offline.css";

const services = createNatsumOfflineServices();
const ccSwitchService = createCcSwitchService();
const fileServices = new Proxy(services.fileService, {
  get(target, property, receiver) {
    if (property === "readdir") return fileService.readdir;
    if (property === "readTextFile") return fileService.readTextFile;
    return Reflect.get(target, property, receiver);
  },
});
const servicesWithFiles = new Proxy(services, {
  get(target, property, receiver) {
    return property === "fileService" ? fileServices : Reflect.get(target, property, receiver);
  },
});
document.documentElement.classList.toggle("platform-mac-desktop",window.__NATSUM_MAC_DESKTOP__ === true);
const web = createWebPlatform();
const platform = {
  ...web,
  openExternal: () => { throw new NatsumDisconnectedError("openExternal"); },
  openFeedback: async () => { throw new NatsumDisconnectedError("openFeedback"); },
  openCommunity: async () => { throw new NatsumDisconnectedError("openCommunity"); },
  canOpenCommunity: async () => false,
};

// 外部链接只响应用户点击，在系统浏览器打开，不把产品页面导航到外部服务。
document.addEventListener("click", (event) => {
  const anchor = event.target instanceof Element ? event.target.closest("a[href]") : null;
  if (!(anchor instanceof HTMLAnchorElement)) return;
  try {
    const target = new URL(anchor.href, window.location.href);
    if (target.origin === window.location.origin && ["http:", "https:"].includes(target.protocol)) return;
  } catch { /* Invalid targets are blocked as well. */ }
  event.preventDefault();
  event.stopImmediatePropagation();
  try{const target=new URL(anchor.href);if(["http:","https:"].includes(target.protocol))void localValue("gloom",{service:"platform",method:"openExternal",args:[target.href]}).catch(()=>{});}catch{/* Invalid targets stay blocked. */}
}, true);

// Internal presentation key only: not a real path, project, or persisted session.
const offlineWorkspaceKey = "natsum://未连接";

type Model = NatsumModel & {engine?: string; loading?: boolean; contextWindow?: number; maxOutputTokens?: number; acceleration?: Record<string, unknown>};
interface PocketWorkspaceSwitcher {
  listWorkspaces():Promise<WebRemoteControlWorkspaceListResult>;
  switchWorkspace(key:string,options?:WebRemoteControlWorkspaceSwitchOptions):Promise<void>;
  startDraft(key:string):Promise<void>;
  openProjectDraft: NonNullable<NonNullable<Parameters<typeof Root>[0]["webRemoteControlWorkspaceSwitcher"]>["openProjectDraft"]>;
}
function connectRuntime(info: WorkspaceInfo, catalog: Model[], initial: Preferences, featureMethods:Record<string,string[]>) {
  const models = createNatsumModelService(catalog);
  const preferences = createPreferences(initial);
  const previous=initial.values["gloom.nativeModelSelection"];
  if(previous&&typeof previous==="object"&&"providerId" in previous&&"modelId" in previous&&typeof previous.providerId==="string"&&typeof previous.modelId==="string")
    models.modelSelectionService.applyNatsumSelection(previous as Parameters<typeof models.modelSelectionService.applyNatsumSelection>[0]);
  const runtime = createChat(info, models);
  let selectionWrite=Promise.resolve();
  const saveSelection=()=>{
    selectionWrite=selectionWrite.catch(()=>{}).then(async()=>{
      const selection=models.getSelection();
      const value=selection?{providerId:selection.provider,modelId:selection.id,...(selection.effort?{options:{reasoningLevel:selection.effort}}:{})}:null;
      if(JSON.stringify(preferences.adapter.getSnapshot().values["gloom.nativeModelSelection"]??null)===JSON.stringify(value))return;
      if(!await preferences.adapter.save({"gloom.nativeModelSelection":value}))
        if(!await preferences.adapter.save({"gloom.nativeModelSelection":value}))throw new Error("模型选择已在其它窗口更新，请重新选择");
    }).catch(error=>{toast(error instanceof Error?error.message:String(error));});
  };
  const stopPersistSelection=models.subscribeSelection(saveSelection);
  if(models.getSelection())saveSelection();
  const serviceBridge=createNatsumServiceBridge({executor:()=>runtime.getView().executor,workspacePath:()=>info.root,onError:error=>toast(error.message),afterCall:async(service,method,args)=>{
    if(service==="tasks"&&!["listTaskMetas","getTaskMeta","previewArchivedTaskDeletion","previewArchivedTaskDeletions"].includes(method))await runtime.refreshSessions();
    if(service==="providerSettings"&&!["getView","resolveModelConfig","testModelConnectivity"].includes(method))await refreshModels();
    if(service==="conversationShare"&&method==="importShare")completeNatsumShareImport((args[0] as {shareCode?:unknown}|undefined)?.shareCode);
  }});
  const providerSettingsNative=featureMethods.providerSettings?.includes("getView")===true;
  const providerSettings=providerSettingsNative?serviceBridge.service<Parameters<typeof Root>[0]["services"]["providerSettingsService"]>("providerSettings"):models.providerSettingsService;
  const providerChanges=providerSettingsNative?providerSettings.onDidChange(()=>{void refreshModels().catch(error=>toast(String(error)));}):undefined;
  const featureServices=localFeatureServices(services,featureMethods,runtime.refreshSessions,serviceBridge,runtime.projectService);
  const broadcast=featureServices.broadcastService??services.broadcastService;
  const local = {
    ...featureServices,
    ...localAccountServices(preferences),
    settingService: preferences.settingService,
    modelSelectionService: models.modelSelectionService,
    providerSettingsService: providerSettings,
    projectService: runtime.projectService,
    broadcastService: new Proxy(broadcast, {
      get: (target, key) => key === "onMessage" ? (listener:Parameters<typeof broadcast.onMessage>[0])=>{
        const project=runtime.onMessage(({channel})=>listener({channel,payload:undefined}));
        const native=featureMethods.broadcast?.includes("onMessage")?target.onMessage(listener):undefined;
        return {dispose(){project.dispose();native?.dispose();}};
      } : Reflect.get(target, key),
    }),
  };
  const connected = createNatsumFullServiceProxy(serviceBridge,local);
  const connectedPlatform:IPlatformService=withNatsumShareImportPlatform(createNatsumNativePlatform({...platform,
    openExternal:url=>{void localValue("gloom",{service:"platform",method:"openExternal",args:[url]}).catch(()=>{});},
    openInFileManager:path=>localValue("gloom",{service:"platform",method:"openInFileManager",args:[path]}),
    openExternalFile:path=>localValue("gloom",{service:"platform",method:"openExternalFile",args:[path]}),
    setReplyLanguage:async(replyLanguage:string)=>updateSettingsAndRefreshSnapshot({settingService:preferences.settingService,patch:{replyLanguage}})}));
  // 复用 Gloom 现有手机 Home/Chat/抽屉布局；导航仍操作同一个 Natsum controller，不另建会话。
  const mobileWorkspaceSwitcher:PocketWorkspaceSwitcher={
    listWorkspaces:async()=>({workspaces:(await runtime.projectService.readProjects()).flatMap(project=>project.roots.map(root=>({workspacePath:root.rootPath,label:project.name,kind:"local" as const,connectionState:"connected" as const}))),
      activeWorkspaceKey:info.root,...(runtime.getView().turns.length ? {activeTaskId:runtime.getView().sessionId} : {})}),
    async switchWorkspace(key,options){
      await navigateNatsumWorkspace({...runtime,info},key,options?.taskId);
    },
    async startDraft(key){
      await navigateNatsumWorkspace({...runtime,info},key);
    },
    async openProjectDraft(request){
      const target=await runtime.projectService.prepareSession(request.projectId ? {projectId:request.projectId,hostId:request.hostId} : undefined);
      await navigateNatsumWorkspace({...runtime,info},target.workspacePath);
    },
  };
  async function refreshModels() {
      const [next,status] = await Promise.all([localValue<{models: Model[]}>("models", {}),getWorkspaceInfo()]);
      Object.assign(info,status);
      models.updateModels(next.models);
      catalog.splice(0, catalog.length, ...next.models);
      runtime.publish();
  }
  return { ...runtime, mobileWorkspaceSwitcher, platform:connectedPlatform, services: connected, models, catalog, preferences, info, featureMethods, providerSettingsNative,
    dispose(){stopPersistSelection();providerChanges?.dispose();serviceBridge.dispose();runtime.dispose();},
    refreshModels,
  };
}
export type Runtime = ReturnType<typeof connectRuntime>;
async function navigateNatsumWorkspace(runtime:Pick<Runtime,"info"|"getView"|"openSharedSession">, workspace:string, taskId?:string) {
  if (workspace === runtime.info.root) {
    if (!await runtime.openSharedSession(taskId)) throw new Error(runtime.getView().notice || "无法打开会话");
    return;
  }
  // 目录必须先经 Host 验证；旧页面离开只 detach，后台运行仍归服务端所有。
  const info = await getWorkspaceInfo(AbortSignal.timeout(10000), workspace);
  if (info.root !== workspace) throw new Error("服务端未切换到所选项目目录");
  window.location.assign(workspaceNavigationUrl(workspace, taskId));
}
const remoteChanges=new WeakMap<Runtime,Promise<void>>();
function syncRemoteSelection(runtime:Runtime):Promise<void> {
  if(window.__NATSUM_POCKET__===true)return Promise.resolve();
  // 顺序提交，并在提交时读取最新选择，防止快速切换的旧请求晚到而重开已停用通道。
  const next=(remoteChanges.get(runtime)??Promise.resolve()).catch(()=>{}).then(async()=>{
    const selection=runtime.models.getSelection();
    if(!selection)return;
    try{await localValue("remote",{op:"selection",provider:selection.provider==="DeekSuck"?"DeekSuck":"oMLX",model:selection.id});}
    finally{window.dispatchEvent(new Event("natsum:remote-status-changed"));}
  });
  remoteChanges.set(runtime,next);return next;
}
const noEvents = () => () => {};
const emptyPreferences = () => undefined;

// 单轮 usage → DSH TokenUsageProjection（不相交计数），供轮尾 UsagePill 复用。
function turnUsageProjection(usage: Record<string, unknown>) {
  const num = (value: unknown) => typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : undefined;
  const input = num(usage.prompt_tokens) ?? num(usage.input_tokens);
  const output = num(usage.completion_tokens) ?? num(usage.output_tokens);
  const details = usage.prompt_tokens_details as Record<string, unknown> | undefined;
  const read = num(details?.cached_tokens) ?? num(usage.cached_tokens) ?? num(usage.cache_read_input_tokens);
  const write = num(usage.cache_creation_input_tokens);
  if (input === undefined && output === undefined) return undefined;
  return {
    uncachedInputTokens: Math.max(0, (input ?? 0) - (read ?? 0) - (write ?? 0)),
    cacheReadTokens: read ?? 0,
    cacheWriteTokens: write ?? 0,
    outputTokens: output ?? 0,
    inputKnown: input !== undefined,
    outputKnown: output !== undefined,
    cacheKnown: read !== undefined,
    partial: false,
  };
}

function NatsumApp() {
  const [user, setUser] = useState<DeekSuckUser>();
  const [accountOpen, setAccountOpen] = useState(false);
  const [accountEnabled, setAccountEnabled] = useState(false);
  const [runtime, setRuntime] = useState<Runtime>();
  const accountChanged=useCallback(async()=>{if(runtime){await runtime.refreshModels();await syncRemoteSelection(runtime).catch(()=>{});}},[runtime]);
  useEffect(()=>{
    if(!runtime || window.__NATSUM_POCKET__===true)return;
    const sync=()=>{void syncRemoteSelection(runtime).catch(()=>{});};
    sync();return runtime.models.subscribeSelection(sync);
  },[runtime]);
  useSyncExternalStore(runtime?.chat.subscribe ?? noEvents,()=>{
    if(!runtime)return undefined;
    const view=runtime.getView(),turn=view.turns.at(-1),selection=runtime.models.getSelection();
    return [view.executor,turn?.state,turn?.executor,selection?.provider,selection?.id,selection?.effort].join("/");
  });
  const [conversationView,setConversationView] = useState<"conversation"|"trajectory"|"stats">("conversation");
  // 轨迹/统计 tab 只在会话真正开始后出现：空草稿不显示视图切换，避免与欢迎态割裂。
  const conversationStarted = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents, ()=> (runtime?.getView().turns.length ?? 0) > 0);
  // 轨迹/统计仅 DSH 内核显示：非 DSH 默认对话页并隐藏顶行三个切换标签。
  // 显式选择 dsh 即显示；auto 路由时以最近一轮实际执行器判定。
  const dshKernel = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents, ()=>{
    const view=runtime?.getView(),last=view?.turns.at(-1);
    const explicit=view&&view.executor!=="auto"&&view.executor!=="model"?view.executor:null;
    return (explicit ?? last?.executor ?? "auto")==="dsh";
  });
  useEffect(()=>{if(!dshKernel)setConversationView("conversation");},[dshKernel]);
  const [tool,setTool] = useState<InlineTool>(null);
  const sessionId = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents,()=>runtime?.getView().sessionId);
  useEffect(()=>{setConversationView("conversation");setTool(null);},[sessionId]);
  // ＋菜单计划项与模型下拉协作项的勾选态来自真实模式投影；顶行与 footer 不再显示计划标识。
  const planActive = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents,()=>runtime?.getView().mode.plan?.active === true);
  const teamEnabled = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents,()=>runtime?.getView().mode.teamEnabled === true);
  const saved = useSyncExternalStore(runtime?.preferences.adapter.subscribe ?? noEvents,
    runtime?.preferences.adapter.getSnapshot ?? emptyPreferences);
  const chatPrefs = chatPreferences(saved?.values ?? {});
  // Turn counts and final statistics change infrequently. Leave token streaming to Gloom's row store.
  useSyncExternalStore(runtime?.chat.subscribe ?? noEvents, () => {
    const view = runtime?.getView();
    const tail = view?.turns.at(-1);
    return [view?.sessionId, tail?.id, tail?.ended, tail?.usage?.completion_tokens].join("/");
  });
  const turnUsage = Object.fromEntries((runtime?.getView().turns ?? []).filter(t => t.usage).map(t => [t.id, {
    prompt_tokens: typeof t.usage?.prompt_tokens === "number" ? t.usage.prompt_tokens : undefined,
    completion_tokens: typeof t.usage?.completion_tokens === "number" ? t.usage.completion_tokens : undefined,
    total_tokens: typeof t.usage?.total_tokens === "number" ? t.usage.total_tokens : undefined,
  }]));
  useEffect(() => () => runtime?.dispose(), [runtime]);
  useEffect(()=>{
    if(!runtime)return;
    const refresh=()=>{if(document.visibilityState==="visible")void runtime.refreshModels().catch(()=>{});};
    window.addEventListener("focus",refresh);
    document.addEventListener("visibilitychange",refresh);
    return ()=>{window.removeEventListener("focus",refresh);document.removeEventListener("visibilitychange",refresh);};
  },[runtime]);
  useEffect(()=>{
    const open=()=>setAccountOpen(true);
    window.addEventListener("natsum:open-account",open);
    return ()=>window.removeEventListener("natsum:open-account",open);
  },[]);
  useEffect(()=>{
    const failed=(event:Event)=>{
      const message=(event as CustomEvent<{message?:string}>).detail?.message;
      if(message)toast(message);
    };
    window.addEventListener("natsum:platform-error",failed);
    return ()=>window.removeEventListener("natsum:platform-error",failed);
  },[]);
  const [root, setRoot] = useState<string>();
  const [connection, setConnection] = useState<"disconnected" | "connecting" | "ready">(
    import.meta.env.VITE_NATSUM_FILES_ENABLED ? "connecting" : "disconnected",
  );
  const fileRevision = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents, () => runtime?.getView().fileRevision ?? 0);
  useEffect(() => subscribeFileServiceDisconnect(() => {
    setRoot(undefined);
    setRuntime(undefined);
    setConnection("disconnected");
  }), []);
  useEffect(() => {
    if (!import.meta.env.VITE_NATSUM_FILES_ENABLED) return;
    const controller = new AbortController();
    void getWorkspaceInfo(controller.signal).then(async info => {
      let live: Runtime | undefined;
      if (info.omlxEnabled) {
        const [catalog, settings, features] = await Promise.allSettled([
          requestLocal("models", {}, AbortSignal.any([controller.signal, AbortSignal.timeout(8000)])).then(async response => {
            if (!response.ok) return [];
            return (await response.json()).value.models as Model[];
          }),
          localValue<Preferences>("settings", {}),
          localValue<Record<string,string[]>>("gloom",{service:"runtime",method:"describe"}),
        ]);
        if (controller.signal.aborted) return;
        if (settings.status === "fulfilled" && features.status === "fulfilled") {
          live = connectRuntime(info, catalog.status === "fulfilled" ? catalog.value : [], settings.value,features.value);
          const sessionId = new URL(window.location.href).searchParams.get("session");
          if (sessionId) await live.openSharedSession(sessionId);
        }
      }
      if (controller.signal.aborted) { live?.dispose(); return; }
      setAccountEnabled(info.deeksuckEnabled === true);
      setRuntime(live);
      setRoot(info.root);
      setConnection("ready");
    }, () => {
      if (!controller.signal.aborted) setConnection("disconnected");
    });
    return () => { controller.abort(); };
  }, []);

  const openWorkspace = useCallback(async (workspace:string, taskId?:string) => {
    if (!runtime) throw new Error("本机工作区尚未连接");
    await navigateNatsumWorkspace(runtime,workspace,taskId);
  }, [runtime]);
  useEffect(()=>{
    const removed=(event:Event)=>{
      const root=(event as CustomEvent<{root:string}>).detail?.root;
      if(root)void openWorkspace(root).catch(error=>toast(String(error)));
    };
    window.addEventListener("natsum:workspace-removed",removed);
    return ()=>window.removeEventListener("natsum:workspace-removed",removed);
  },[openWorkspace]);

  const openFile = (entry: {path: string; type: "file" | "directory"}) => {
    if (entry.type !== "file" || connection !== "ready") return;
    window.dispatchEvent(new CustomEvent("natsum:open-file",{detail:{workspacePath:root,revealPath:entry.path}}));
  };
  if (connection === "connecting") return <div className="natsum-wait" role="status">正在连接本机工作区…</div>;
  const rootProps = {
    isDesktop: !!runtime && window.__NATSUM_POCKET__!==true,
    isMacDesktop: window.__NATSUM_MAC_DESKTOP__ === true,
    services: runtime?.services ?? (connection === "ready" ? servicesWithFiles : services), platform:runtime?.platform ?? platform, natsumOffline: true,
    initialWorkspaceAbsPath: root ?? offlineWorkspaceKey, restoreSession: false, allowOpenWorkspace: false,
    ...(window.__NATSUM_POCKET__===true && runtime ? {webRemoteControlWorkspaceSwitcher:runtime.mobileWorkspaceSwitcher,
      initialWebRemoteControlMobileNavigationIntent:"chat" as const,composerClientNamespace:"natsum-pocket"} : {}),
    allowRemoteWorkspace: false, webRemoteControlFeatureEnabled: false,
  } as Parameters<typeof Root>[0];
  const projectTree = root && <DumpsWorkspaceTree key={fileRevision} root={root} service={fileService} onOpen={openFile}/>;
  // 运行记录按 DSH 方案拆为顶行 tab：轨迹/统计直接替换会话内容区，不再占用独立页面头部。
  const conversationPage = conversationView !== "conversation" && runtime && conversationStarted && dshKernel && <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" aria-label={conversationView === "trajectory" ? "轨迹" : "统计"}>
    <div className="min-h-0 flex-1 overflow-auto"><DumpsNativeSlot kind={conversationView} className="h-full"/></div>
  </main>;
  const conversationViewTabs = runtime && conversationStarted && dshKernel && <div className="flex items-center gap-0.5 [app-region:no-drag]" data-testid="natsum-conversation-view-tabs" role="tablist" aria-label="会话视图">
    {([["conversation","对话"],["trajectory","轨迹"],["stats","统计"]] as const).map(([id,label])=>
      <button key={id} type="button" role="tab" aria-selected={conversationView===id}
        data-testid={`natsum-view-tab-${id}`} data-active={conversationView===id?"true":undefined}
        onClick={()=>setConversationView(id)}
        className={"rounded-md px-2 py-1 text-ui-base transition-colors " + (conversationView===id ? "bg-surface-hover text-foreground" : "text-foreground-subtle hover:text-foreground")}>
        {label}
      </button>)}
  </div>;
  // ＋菜单会话级动作：计划模式开关（标识只随 composer 内 ConversationBadges 显示）；
  // 会话目标/工作流沿用 SessionInline 的既有面板。
  const composerSessionActions = runtime && (kernelCapabilityAny(runtime,"planMode") || kernelCapability(runtime,"goals") || kernelCapabilityAny(runtime,"workflow")) ? [
    ...(kernelCapabilityAny(runtime,"planMode") ? [{
      id:"plan", label:"计划模式", checked:planActive,
      icon:<LightbulbIcon className="size-4 shrink-0"/>,
      onSelect:()=>{void runtime.modes.change("plan",{active:!planActive});},
    }] : []),
    ...(kernelCapability(runtime,"goals") ? [{
      id:"goal", label:"会话目标", checked:tool==="goal",
      icon:<GoalIcon className="size-4 shrink-0"/>,
      onSelect:()=>setTool(current=>current==="goal"?null:"goal"),
    }] : []),
    ...(kernelCapabilityAny(runtime,"workflow") ? [{
      id:"workflow", label:"工作流", checked:tool==="workflow",
      icon:<Workflow className="size-4 shrink-0"/>,
      onSelect:()=>setTool(current=>current==="workflow"?null:"workflow"),
    }] : []),
  ] : undefined;
  // 多智能体协作参考 DSH 放进模型选择下拉（footer 选项），不放会话 footer。
  const modelSelectionFooterActions = runtime && kernelCapability(runtime,"teams") ? [{
    key:"agent-team", label:"多智能体协作",
    tooltip:teamEnabled?"关闭智能体团队协作，停止共享任务工具与团队协调指令":"开启智能体团队协作",
    selected:teamEnabled,
    onSelect:()=>{void runtime.modes.change("team",{enabled:!teamEnabled});},
  }] : undefined;
  const shell=<NatsumIntegration.Provider value={{
      username: user?.username,
      nativeGloomPlugins:runtime ? kernelCapability(runtime,"nativePluginManagement") : false,
      workflowSupported:runtime ? kernelCapability(runtime,"workflow") : false,
      savedWorkflows:runtime && kernelCapability(runtime,"workflow") ? <NatsumWorkflowPanel chat={runtime.chat} workspace={runtime.info.root} selection={runtime.models.getSelection()} executor={runtime.getView().executor}/> : undefined,
      settingsAvailability:runtime ? {mcp:kernelCapability(runtime,"mcp"),subagents:kernelCapability(runtime,"teams"),skill:kernelCapability(runtime,"skills"),commands:kernelCapability(runtime,"commands"),memory:kernelCapability(runtime,"memory"),browser:kernelCapability(runtime,"browserControl")&&typeof runtime.platform.browserViewAttachGuest==="function"&&typeof runtime.platform.onBrowserViewReady==="function",computerUse:kernelCapability(runtime,"computerUse"),hooks:kernelCapability(runtime,"hooks"),remoteDevices:false,dataSync:false,
        shares:["listManagedShares","revokeManagedShare","restoreManagedShare","deleteManagedShare"].every(method=>runtime.featureMethods.conversationShare?.includes(method)),
        worktrees:["listWorktrees","measureWorktree","removeWorktree","pruneWorktrees","onDidChangeWorktrees"].every(method=>runtime.featureMethods.managedWorktreeInventory?.includes(method))} : undefined,
      taskList: runtime?.windowControllerService,
      localProject:root ? {root,tree:projectTree} : undefined,
      openWorkspace:runtime ? openWorkspace : undefined,
      providerSettingsNative:runtime?.providerSettingsNative,
      conversationPage,
      conversationViewTabs,
      composerSessionActions,
      modelSelectionFooterActions,
      conversationInline:runtime ? <SessionInline key={sessionId} runtime={runtime} tool={tool} close={()=>setTool(null)}/> : undefined,
      terminal:runtime?.info.terminalEnabled && !runtime.featureMethods.terminal?.includes("create") ? <WorkspaceTerminal runtime={runtime}/> : undefined,
      changes:runtime && !runtime.featureMethods.git?.includes("getChanges") ? <DumpsNativeSlot kind="changes" onOpenFile={path=>openFile({path,type:"file"})}/> : undefined,
      composerPermission: runtime ? <AgentPermission runtime={runtime}/> : undefined,
      composerTools: runtime ? <SessionControls runtime={runtime}/> : undefined,
      // 对话框底部统计固定采用 DSH 底部统计（detailed）：计数·TPS＋总量胶囊＋可点开的「会话统计」弹窗。
      composerStats: runtime ? <DumpsComposerStats chat={runtime.chat} mode="detailed" catalog={runtime.catalog}/> : undefined,
      chatPresentation: {...getDumpsPresentationPolicy(chatPrefs), performanceUsage: chatPrefs.performanceUsage}, turnUsage,
      turnUsagePill: runtime ? (turnId: string) => {
        const usage = runtime.getView().turns.find(item => item.id === turnId)?.usage as Record<string, unknown> | undefined;
        const projection = usage ? turnUsageProjection(usage) : undefined;
        return projection ? <UsagePill usage={projection} mode="detailed" t={dumpsStatsTranslate} /> : undefined;
      } : undefined,
      showAccount: accountEnabled ? () => setAccountOpen(true) : undefined,
      settings: runtime ? section => settingsFor(runtime, section) : undefined,
      ccSwitch: ccSwitchService,
      // 本机供应商面板（oMLX/DeekSuck＋自动路由）内嵌进原生模型设置分区，合成单一组件。
      localModelProviders: runtime ? <LocalModels runtime={runtime}/> : undefined,
    }}>
    {accountEnabled && <AccountDialog open={accountOpen} onOpenChange={setAccountOpen} user={user} onUser={setUser} onChanged={accountChanged} runtime={runtime}/>}
    {!runtime && <div className="natsum-offline-status" role="status">
      <span className="natsum-offline-dot"/>{connection==="ready"?"文件服务已连接，模型与任务未连接":"本机工作区服务未就绪"}
    </div>}
    <div data-testid="natsum-gloom-page" className="natsum-offline-root">
      <NatsumConversation.Provider value={runtime?.chat ?? null}><Root {...rootProps}/></NatsumConversation.Provider>
    </div>
    </NatsumIntegration.Provider>;
  return <AppErrorBoundary><GloomIntlProvider>
    {runtime?<NativeDumpsProvider runtime={runtime}>{shell}</NativeDumpsProvider>:shell}
  </GloomIntlProvider>
  </AppErrorBoundary>;
}

createRoot(document.getElementById("root")!).render(<NatsumApp />);
