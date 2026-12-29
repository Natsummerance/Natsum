import {workflowService} from "./natsum-workflow/index.js";
import {localAccountServices,siteBilling} from "./natsum-local-services.js";
import {withNatsumShareImportPlatform,completeNatsumShareImport} from "./natsum-share-import.js";
import {localFeatureServices} from "./natsum-local-features.js";
import {hasSessionFeature,kernelCapability,kernelCapabilityAny} from "./natsum-capabilities.js";
import {updateSettingsAndRefreshSnapshot} from "../../ui/src/hooks/useSettingService.js";
import { SessionControls } from "./natsum-session-controls.js";
import { AgentPermission } from "./natsum-agent-controls.js";
import "core-js/stable/array/to-sorted";
import "core-js/stable/array/to-reversed";
import "core-js/stable/object/group-by";
import { useCallback, useContext, useSyncExternalStore, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import type {IPlatformService,WebRemoteControlWorkspaceListResult,WebRemoteControlWorkspaceSwitchOptions} from "@gloom/shared";
import { AppErrorBoundary, GloomIntlProvider, Root, ServiceProvider } from "@gloom/ui";
import { DumpsWorkspaceTree } from "@natsum/dumps-workspace";
import { NatsumIntegration, type ReadNatsumSubagent } from "../../ui/src/NatsumIntegration.js";
import { DumpsComposerStats, UsagePill, dumpsStatsTranslate } from "@natsum/dumps-performance";
import { AccountDialog, createDeekSuckSession } from "./natsum-account.js";
import type { DeekSuckUser } from "./natsum-account.js";
import { NativeDumpsProvider, DumpsNativeSlot } from "./natsum-native-dumps-host.js";
import { WorkspaceTerminal } from "./natsum-plugins.js";
import { createPreferences, type Preferences } from "./natsum-preferences.js";
import { getDumpsPresentationPolicy } from "@natsum/dumps-settings";
import { LocalModels, chatPreferences, settingsFor } from "./natsum-settings.js";
import { createCcSwitchService } from "./natsum-cc-switch.js";
import { createWebPlatform } from "./platform/index.js";
import { createNatsumOfflineServices, NatsumDisconnectedError } from "./natsum-offline-services.js";
import { fileService, getWorkspaceInfo, WorkspaceTransportError, type WorkspaceInfo } from "./natsum-files.js";
import { createNatsumModelService, type NatsumModel } from "./natsum-model-service.js";
import { createChat, isTeamCall, localValue } from "./natsum-chat.js";
import type { SideSession } from "./natsum-conversation/index.js";
import {useKnowledge,routeOnion} from "./natsum-knowledge/index.js";
import {mountedPocket,requestLocal,serviceError,workspaceNavigationUrl} from "./natsum-workspace.js";
import {toast} from "../../ui/src/components/ui/toast.js";
import {createNatsumServiceBridge} from "./natsum-service-channel.js";
import {createNatsumFullServiceProxy} from "./natsum-full-service-proxy.js";
import {createNatsumNativePlatform} from "./natsum-native-platform.js";
import { NatsumConversation, selectionSideClientNamespace } from "../../ui/src/v4/NatsumConversation.js";
import "./styles.css";
import "./natsum-offline.css";

const services = createNatsumOfflineServices();
const ccSwitchService = createCcSwitchService();
async function computerControl(action?:boolean|"accessibility"|"screen_recording") {
  const service="cuaPermission";
  if(typeof action==="string") {
    await localValue("gloom",{service,method:"openOnboarding",args:[{initialPermission:action}]});
  }
  const setting=typeof action==="boolean";
  return localValue<{enabled:boolean;available:boolean;platform?:"darwin"|"win32";reason?:string;accessibility?:string;screenRecording?:string}>(
    "gloom",{service,method:setting?"setControl":"getControl",args:setting?[action]:[]});
}
async function browserResearch(enabled?:boolean) {
  const op=enabled===undefined?"browser":"setBrowser";
  return (await localValue<{enabled:boolean}>("knowledge",{op,enabled})).enabled;
}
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
// Web 入口没有 Electron preload：__NATSUM_MAC_DESKTOP__ 缺失时按 UA 推断。
// 否则设置页电脑控制的 availability 落到 local-linux，mac 上误报不支持。
if (window.__NATSUM_MAC_DESKTOP__ === undefined) {
  window.__NATSUM_MAC_DESKTOP__ = /Macintosh|Mac OS X/.test(navigator.userAgent) && !/iPhone|iPad|iPod/.test(navigator.userAgent);
}
const isMacDesktop = window.__NATSUM_DESKTOP_PLATFORM__ ? window.__NATSUM_DESKTOP_PLATFORM__ === "darwin" : window.__NATSUM_MAC_DESKTOP__ === true;
const isWindowsDesktop = window.__NATSUM_DESKTOP_PLATFORM__ ? window.__NATSUM_DESKTOP_PLATFORM__ === "win32" : /Windows NT/.test(navigator.userAgent);
document.documentElement.classList.toggle("platform-mac-desktop",isMacDesktop);
document.documentElement.classList.toggle("platform-windows-desktop",isWindowsDesktop);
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
    if (target.origin === window.location.origin && (["http:", "https:"].includes(target.protocol)
      || (target.protocol === "blob:" && anchor.hasAttribute("download")))) return;
  } catch { /* Invalid targets are blocked as well. */ }
  event.preventDefault();
  event.stopImmediatePropagation();
  try{const target=new URL(anchor.href);if(!routeOnion(target.href) && ["http:","https:"].includes(target.protocol))void localValue("gloom",{service:"platform",method:"openExternal",args:[target.href]}).catch(()=>{});}catch{/* Invalid targets stay blocked. */}
}, true);

// Internal presentation key only: not a real path, project, or persisted session.
const offlineWorkspaceKey = "natsum://未连接";
const nativeDesktop=window.__NATSUM_POCKET__!==true && "gloom" in window;

type Model = NatsumModel & {engine?: string; loading?: boolean; contextWindow?: number; maxOutputTokens?: number; acceleration?: Record<string, unknown>};
interface PocketWorkspaceSwitcher {
  listWorkspaces():Promise<WebRemoteControlWorkspaceListResult>;
  switchWorkspace(key:string,options?:WebRemoteControlWorkspaceSwitchOptions):Promise<void>;
  startDraft(key:string):Promise<void>;
  openProjectDraft: NonNullable<NonNullable<Parameters<typeof Root>[0]["webRemoteControlWorkspaceSwitcher"]>["openProjectDraft"]>;
}
function connectRuntime(info: WorkspaceInfo, initial: Preferences, featureMethods:Record<string,string[]>) {
  const catalog:Model[]=[];
  const models = createNatsumModelService(catalog);
  const preferences = createPreferences(initial);
  let restoreSelection=initial.values["gloom.nativeModelSelection"];
  let revision=0,disposed=false;
  let catalogState={loading:!!info.omlxEnabled,error:"",revision};
  const runtime = createChat(info, models, undefined, preferences.adapter);
  let selectionWrite=Promise.resolve();
  // A history restore, model refresh or unmounted composer must never rewrite the user's default.
  const saveSelection=(selection:NonNullable<ReturnType<typeof models.getSelection>>)=>{
    selectionWrite=selectionWrite.catch(()=>{}).then(async()=>{
      const value={providerId:selection.provider,modelId:selection.id,...(selection.effort?{options:{reasoningLevel:selection.effort}}:{})};
      if(JSON.stringify(preferences.adapter.getSnapshot().values["gloom.nativeModelSelection"]??null)===JSON.stringify(value))return;
      if(!await preferences.adapter.save({"gloom.nativeModelSelection":value}))throw new Error("模型选择已在其它窗口更新，请重新选择");
    }).catch(error=>{toast(error instanceof Error?error.message:String(error));});
  };
  const stopPersistSelection=models.onPreference(saveSelection);
  const serviceBridge=createNatsumServiceBridge({
    batchEvents:window.__NATSUM_POCKET__===true && window.__NATSUM_BASE_PATH__ ? "web-remote-replayable"
      : nativeDesktop ? "desktop-continuous" : true,
    executor:()=>runtime.getView().executor,watchExecutor:runtime.chat.subscribe,workspacePath:()=>info.root,
    // 多批并行事件都超时，只保留一条同类超时提示。各项授权和业务错误照常显示。
    onError:error=>toast(error.message,mountedPocket()?{dedupeKey:"natsum-pocket:"+error.message}
      :nativeDesktop&&(error.name==="AbortError"||error.name==="TimeoutError")
        ?{dedupeKey:"natsum-events:"+error.name+":"+error.message}:undefined),
    afterCall:async(service,method,args)=>{
    if(service==="tasks"&&!/^(list|get|read|preview|initialize|release|query|subscribe|unsubscribe|resync)/.test(method))await runtime.refreshSessions();
    if(service==="providerSettings"&&!["getView","resolveModelConfig","testModelConnectivity"].includes(method))await refreshModels();
    if(service==="conversationShare"&&method==="importShare")completeNatsumShareImport((args[0] as {shareCode?:unknown}|undefined)?.shareCode);
  }});
  const providerSettingsNative=featureMethods.providerSettings?.includes("getView")===true;
  const providerSettings=serviceBridge.service<Parameters<typeof Root>[0]["services"]["providerSettingsService"]>("providerSettings");
  const providerChanges=featureMethods.providerSettings?.includes("onDidChange")
    ?providerSettings.onDidChange(()=>{void refreshModels().catch(error=>toast(String(error)));}):undefined;
  const featureServices=localFeatureServices(featureMethods,serviceBridge,runtime.projectService,info.root);
  const broadcast=featureServices.broadcastService??services.broadcastService;
  const accountSession=createDeekSuckSession(info.deeksuckEnabled===true);
  const local = {
    ...featureServices,
    ...localAccountServices(preferences,models.modelSelectionService),
    oauthService:accountSession.service,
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
  const connected = createNatsumFullServiceProxy(serviceBridge,local,runtime.windowControllerService.subscribe);
  const hostPlatform:IPlatformService=withNatsumShareImportPlatform(createNatsumNativePlatform({...platform,
    openExternal:url=>{void localValue("gloom",{service:"platform",method:"openExternal",args:[url]}).catch(()=>{});},
    openInFileManager:path=>localValue("gloom",{service:"platform",method:"openInFileManager",args:[path]}),
    openExternalFile:path=>localValue("gloom",{service:"platform",method:"openExternalFile",args:[path]}),
    // CUA 权限引导：macOS 系统设置对应面板由后端打开；缺这两个方法时
    // supportsLocalMacCuaPermissionOnboarding 为假，电脑控制入口与设置页降级。
    openCuaPermissionOnboarding:async(options)=>localValue("gloom",{service:"cuaPermission",method:"openOnboarding",args:[options||{}]}),
    cancelCuaPermissionOnboarding:operationId=>{void localValue("gloom",{service:"cuaPermission",method:"cancelOnboarding",args:[operationId]}).catch(()=>{});},
    setReplyLanguage:async(replyLanguage:string)=>updateSettingsAndRefreshSnapshot({settingService:preferences.settingService,patch:{replyLanguage}})}));
  // 桌面构建会整体替换 Web 平台。洋葱站点必须在最终平台上分流，不能启动系统浏览器。
  const openExternal=(url:string)=>{if(!routeOnion(url))hostPlatform.openExternal(url);};
  const connectedPlatform=new Proxy(hostPlatform,{get(target,key,receiver){
    return key==="openExternal" ? openExternal : Reflect.get(target,key,receiver);
  }});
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
  async function refreshModels(initial=false) {
    const request=++revision;
    catalogState={...catalogState,loading:true};
    runtime.publish();
    try{
      const [next,status]=await Promise.all([
        localValue<{models:Model[]}>("models",{}),
        initial?Promise.resolve(info):getWorkspaceInfo(AbortSignal.timeout(nativeDesktop?45000:10000)),
      ]);
      if(disposed||request!==revision)return;
      if(status.root!==info.root)throw new Error("工作区已切换，请重新打开模型设置");
      // Pocket 可能先恢复历史再收到模型目录，只取当前会话，不能复用发请求时的旧会话。
      const opened=runtime.getView().turns.at(-1);
      models.updateModels(next.models, opened?.model ? {providerId:opened.provider||"oMLX",modelId:opened.model,
        ...(opened.effort?{options:{reasoningLevel:opened.effort}}:{})} : undefined);
      Object.assign(info,status);
      catalog.splice(0,catalog.length,...next.models);
      const saved=restoreSelection;
      if(saved && typeof saved==="object" && "providerId" in saved && "modelId" in saved &&
          typeof saved.providerId==="string" && typeof saved.modelId==="string" && !models.getSelection()){
        models.modelSelectionService.applyNatsumSelection(saved as Parameters<typeof models.modelSelectionService.applyNatsumSelection>[0]);
      }
      if(models.getSelection())restoreSelection=undefined;
      catalogState={loading:false,error:"",revision};
    }catch(error){
      if(disposed||request!==revision)return;
      catalogState={loading:false,error:error instanceof Error?error.message:"暂时无法读取模型目录",revision};
      throw error;
    }finally{if(!disposed&&request===revision)runtime.publish();}
  }
  if(info.omlxEnabled)void refreshModels(true).catch(()=>{ /* 错误由目录状态展示，保留工作区和登录入口。 */ });
  return { ...runtime, mobileWorkspaceSwitcher, platform:connectedPlatform, services: connected, models, catalog, preferences, info, featureMethods, providerSettingsNative,
    accountSession,
    getCatalogState:()=>catalogState,
    dispose(){disposed=true;accountSession.dispose();stopPersistSelection();providerChanges?.dispose();serviceBridge.dispose();runtime.dispose();},
    refreshModels,
  };
}
export type Runtime = ReturnType<typeof connectRuntime>;
// 项目树和窗口控制器可能在同一次点击中同时请求切换。只提交一次导航。
let pendingNavigation:{url:string;request:Promise<void>}|undefined;
async function navigateNatsumWorkspace(runtime:Pick<Runtime,"info"|"getView"|"openSharedSession">, workspace:string, taskId?:string) {
  if (workspace === runtime.info.root) {
    if (!await runtime.openSharedSession(taskId)) throw new Error(runtime.getView().notice || "无法打开会话");
    return;
  }
  // 目录必须先经 Host 验证；旧页面离开只 detach，后台运行仍归服务端所有。
  const url=workspaceNavigationUrl(workspace, taskId);
  if(pendingNavigation?.url===url)return pendingNavigation.request;
  const navigation={url,request:Promise.resolve()};
  pendingNavigation=navigation;
  const clear=()=>{if(pendingNavigation===navigation)pendingNavigation=undefined;};
  navigation.request=getWorkspaceInfo(AbortSignal.timeout(10000),workspace).then(info=>{
    if(pendingNavigation!==navigation)return;
    if(info.root!==workspace)throw new Error("工作区未切换到所选目录");
    window.location.assign(url);
    window.setTimeout(clear,2000);
  }).catch(error=>{clear();throw error;});
  return navigation.request;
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
// Gloom 在内部 Provider 解析桌面或 Pocket 偏好后更新 html.lang。
// 宿主根节点在该 Provider 外，跟随最终语言，避免另存一份独立设置。
function observeLanguage(notify: () => void) {
  const observer = new MutationObserver(notify);
  observer.observe(document.documentElement, {attributes:true,attributeFilter:["lang"]});
  return () => observer.disconnect();
}
const emptyPreferences = () => undefined;

// 单轮 usage → DSH TokenUsageProjection（不相交计数），供轮尾 UsagePill 复用。
function turnUsageProjection(usage: Record<string, unknown>) {
  const num = (value: unknown) => typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : undefined;
  const input = num(usage.prompt_tokens) ?? num(usage.input_tokens) ?? num(usage.inputTokens) ?? num(usage.uncachedInputTokens);
  const output = num(usage.completion_tokens) ?? num(usage.output_tokens) ?? num(usage.outputTokens);
  const details = usage.prompt_tokens_details as Record<string, unknown> | undefined;
  const read = num(details?.cached_tokens) ?? num(usage.cached_tokens) ?? num(usage.cache_read_input_tokens) ?? num(usage.cacheReadTokens);
  const write = num(usage.cache_creation_input_tokens) ?? num(usage.cacheWriteTokens);
  const separateInput=num(usage.uncachedInputTokens) ?? (usage.prompt_tokens===undefined?num(usage.input_tokens):undefined);
  if (input === undefined && output === undefined) return undefined;
  return {
    uncachedInputTokens: separateInput ?? Math.max(0, (input ?? 0) - (read ?? 0) - (write ?? 0)),
    cacheReadTokens: read ?? 0,
    cacheWriteTokens: write ?? 0,
    outputTokens: output ?? 0,
    inputKnown: input !== undefined,
    outputKnown: output !== undefined,
    cacheKnown: read !== undefined,
    partial: input===undefined||output===undefined,
  };
}

function sessionUsage(runtime: Runtime | undefined | null) {
  const turnUsage = Object.fromEntries((runtime?.getView().turns ?? []).filter(t => t.usage).map(t => [t.id, {
    prompt_tokens: typeof t.usage?.prompt_tokens === "number" ? t.usage.prompt_tokens : undefined,
    completion_tokens: typeof t.usage?.completion_tokens === "number" ? t.usage.completion_tokens : undefined,
    total_tokens: typeof t.usage?.total_tokens === "number" ? t.usage.total_tokens : undefined,
  }]));
  const turnUsagePill = runtime ? (turnId: string) => {
    const usage = runtime.getView().turns.find(item => item.id === turnId)?.usage;
    const projection = usage ? turnUsageProjection(usage) : undefined;
    return projection ? <UsagePill usage={projection} mode="detailed" turn t={dumpsStatsTranslate} /> : undefined;
  } : undefined;
  return {turnUsage, turnUsagePill};
}

const taskModeFeatures:Record<string,string>={
  build:"read-only",guarded:"workspace-write",plan:"planMode",yolo:"danger-full-access",
};
function planActions(runtime: Runtime) {
  const current=runtime.getView();
  return kernelCapabilityAny(runtime,"nativePlan") && runtime.preferences.adapter.getSnapshot().values["plugin.ui-plan"]!==false ? [{
    id:"plan",label:"计划模式",checked:current.mode.plan?.active===true,disabled:current.mode.locked,
    onSelect:()=>void runtime.modes.change("plan",{active:!runtime.getView().mode.plan?.active},current.sessionId).then(error=>{if(error)toast(error);}),
  }]:[];
}

// Gloom 仍拥有标签与 SessionPane。按 child 读取本机账本，隔离选模、草稿与运行订阅。
function SelectionSideBinding({runtime, parentId, childId, onUnavailable, children}: {
  runtime: Runtime; parentId:string; childId:string; onUnavailable:()=>void; children:ReactNode;
}) {
  const host = useContext(NatsumIntegration);
  const [child,setChild] = useState<Runtime>();
  const workDisclosure = useMemo(() => new Map<string,boolean>(), [childId,host?.chatPresentation?.workDisclosure]);
  useEffect(()=>{
    let closed=false, release: (()=>void) | undefined;
    void localValue<SideSession>("history",{op:"load",sessionId:childId}).then(session=>{
      if(closed)return;
      if(session.id!==childId || session.sessionKind!=="selection_side_chat" || session.parentSessionId!==parentId ||
          !Array.isArray(session.turns) || !session.executor || !session.selection)throw Error("辅助对话不可用");
      const models=createNatsumModelService(runtime.catalog);
      const selected=session.selection;
      const effort=selected.options?.reasoningLevel ?? models.modelSelectionService.getNatsumDefaultEffort(selected.providerId,selected.modelId);
      models.modelSelectionService.applyNatsumSelection({...selected,...(effort?{options:{reasoningLevel:effort}}:{})});
      const side=createChat(runtime.info,models,session,runtime.preferences.adapter);
      const services=new Proxy(runtime.services,{get:(target,key)=>key==="modelSelectionService"
        ? models.modelSelectionService : Reflect.get(target,key)});
      const directory=runtime.models.modelSelectionService.onDidChange(()=>queueMicrotask(()=>{
        if(!closed)models.updateModels(runtime.catalog);
      }));
      release=()=>{directory.dispose();side.dispose();};
      setChild({...runtime,...side,models,services,dispose:release});
    }).catch(error=>{
      if(closed)return;
      toast(error instanceof Error?error.message:String(error));
      onUnavailable();
    });
    return ()=>{closed=true;release?.();};
  },[childId,parentId,runtime,onUnavailable]);
  useSyncExternalStore(child?.chat.subscribe??noEvents,()=>{
    const view=child?.getView(),tail=view?.turns.at(-1);
    return [view?.sessionId,view?.mode.plan?.active,view?.mode.locked,view?.mode.preset,
      tail?.id,tail?.state,tail?.executor,tail?.ended,JSON.stringify(tail?.usage)].join("/");
  });
  if(!child)return null;
  return <ServiceProvider services={child.services} composerClientNamespace={selectionSideClientNamespace(childId)}>
    <NatsumIntegration.Provider value={{
      username:host?.username, nativeGloomPlugins:host?.nativeGloomPlugins,
      chatPresentation:host?.chatPresentation && {...host.chatPresentation,workDisclosure},
      composerPermission:<AgentPermission runtime={child}/>,composerSessionActions:planActions(child), ...sessionUsage(child),
    }}>
      <NatsumConversation.Provider value={child.chat}>{children}</NatsumConversation.Provider>
    </NatsumIntegration.Provider>
  </ServiceProvider>;
}

function OfflineStatus({message,onRetry,revoked=false}:{message:string;onRetry:()=>void;revoked?:boolean}) {
  const url=new URL(location.href);
  const hasTarget=!revoked&&(url.searchParams.has("workspace")||url.searchParams.has("session"));
  url.searchParams.delete("workspace");
  url.searchParams.delete("session");
  return <main className="natsum-wait flex-col text-ui-base">
    <span role="status" className="max-w-sm text-center text-foreground">{message||"工作区连接已中断"}</span>
    <div className="flex items-center gap-3">
      {hasTarget&&<button type="button" className="rounded-md px-3 py-1.5 hover:bg-surface-hover" onClick={()=>location.assign(url)}>返回工作区</button>}
      <button type="button" className="rounded-md bg-foreground px-3 py-1.5 text-background" onClick={onRetry}>{revoked?"返回 Pocket":"重试"}</button>
    </div>
  </main>;
}

function NatsumApp() {
  const english = useSyncExternalStore(observeLanguage, () => /^en\b/i.test(document.documentElement.lang));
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
    return [view.sessionId,view.executor,view.workspaceHooksPresent,view.mode.preset,view.mode.plan?.active,view.mode.locked,view.mode.teamAvailable,turn?.state,turn?.requestedExecutor,turn?.executor,runtime.getCatalogState().revision,selection?.provider,selection?.id,selection?.effort].join("/");
  });
  const [conversationView,setConversationView] = useState<"conversation"|"trajectory"|"stats"|"team">("conversation");
  // 轨迹/统计 tab 只在会话真正开始后出现：空草稿不显示视图切换，避免与欢迎态割裂。
  const conversationStarted = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents, ()=> (runtime?.getView().turns.length ?? 0) > 0);
  // 展示读取的是通用账本，只有 DSH 专有预设与原生控制仍按能力判断。
  const sessionId = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents,()=>runtime?.getView().sessionId);
  const collectionRevision=useSyncExternalStore(runtime?.chat.subscribe ?? noEvents,()=>{
    const turn=runtime?.getView().turns.at(-1);
    const tools=turn?.tools;
    if (!turn || !tools) return undefined;
    for(let i=tools.length-1;i>=0;i--){
      const tool=tools[i];
      if(tool?.state==="succeeded" && tool.name.endsWith("knowledge_collect"))return turn.id+"/"+tool.id;
    }
    return undefined;
  });
  const knowledge=useKnowledge(runtime && sessionId && !mountedPocket()?{
    workspace:runtime.info.root,sessionId,collectionRevision,
    lastAnswer:runtime.getView().turns.at(-1)?.answer?()=>runtime.getView().turns.at(-1)?.answer:undefined,
  }:undefined);
  useEffect(()=>{setConversationView("conversation");},[sessionId]);
  // ＋菜单计划项与模型下拉协作项的勾选态来自真实模式投影；顶行与 footer 不再显示计划标识。
  const teamEnabled = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents,()=>runtime?.getView().mode.teamEnabled === true);
  const hasTeam=useSyncExternalStore(runtime?.chat.subscribe??noEvents,()=>runtime?.getView().turns.some(t=>t.tools?.some(isTeamCall))===true);
  const saved = useSyncExternalStore(runtime?.preferences.adapter.subscribe ?? noEvents,
    runtime?.preferences.adapter.getSnapshot ?? emptyPreferences);
  const chatPrefs = chatPreferences(saved?.values ?? {});
  // Live and virtualized Gloom rows are separate React subtrees. Remember
  // explicit clicks only within this project, conversation and folding policy.
  const workDisclosure = useMemo(() => new Map<string,boolean>(),
    [runtime,sessionId,chatPrefs.transcriptView,chatPrefs.collapseTiming]);
  // Turn counts and final statistics change infrequently. Leave token streaming to Gloom's row store.
  useSyncExternalStore(runtime?.chat.subscribe ?? noEvents, () => {
    const view = runtime?.getView();
    const tail = view?.turns.at(-1);
    return [view?.sessionId, tail?.id, tail?.ended, JSON.stringify(tail?.usage)].join("/");
  });
  useEffect(() => () => runtime?.dispose(), [runtime]);
  useEffect(()=>{
    if(!runtime)return;
    const refresh=()=>{if(document.visibilityState==="visible")void runtime.refreshModels().catch(()=>{});};
    // 窗口初次展示和前台切换会同时触发 focus、visibilitychange。首载或刷新中沿用当前请求。
    // 重新联网、切换账号和供应商后的强制刷新仍会分配新 revision。
    const resume=()=>{if(!nativeDesktop||!runtime.getCatalogState().loading)refresh();};
    window.addEventListener("focus",resume);
    window.addEventListener("online",refresh);
    document.addEventListener("visibilitychange",resume);
    return ()=>{
      window.removeEventListener("focus",resume);
      window.removeEventListener("online",refresh);
      document.removeEventListener("visibilitychange",resume);
    };
  },[runtime]);
  useEffect(()=>{
    const close=()=>setAccountOpen(false);
    const signedOut=()=>{setUser(undefined);void accountChanged().catch(error=>toast(String(error)));};
    window.addEventListener("natsum:account-logout",signedOut);
    window.addEventListener("natsum:close-account",close);
    const open=()=>setAccountOpen(true);
    window.addEventListener("natsum:open-account",open);
    return ()=>{
      window.removeEventListener("natsum:open-account",open);
      window.removeEventListener("natsum:close-account",close);
      window.removeEventListener("natsum:account-logout",signedOut);
    };
  },[accountChanged]);
  useEffect(()=>{runtime?.accountSession.set(user);},[user,runtime]);
  useEffect(()=>{
    const failed=(event:Event)=>{
      const message=(event as CustomEvent<{message?:string}>).detail?.message;
      if(message)toast(message);
    };
    window.addEventListener("natsum:platform-error",failed);
    return ()=>window.removeEventListener("natsum:platform-error",failed);
  },[]);
  const [root, setRoot] = useState<string>();
  const [failure,setFailure]=useState("");
  const [connection, setConnection] = useState<"disconnected" | "connecting" | "ready" | "failed" | "revoked">(
    import.meta.env.VITE_NATSUM_FILES_ENABLED ? "connecting" : "disconnected",
  );
  const [boot, setBoot] = useState(0);
  const bootAttempts = useRef(0);
  const fileRevision = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents, () => runtime?.getView().fileRevision ?? 0);
  useEffect(() => {
    if (!import.meta.env.VITE_NATSUM_FILES_ENABLED) return;
    const controller = new AbortController();
    let retry:number|undefined;
    const retryBoot=()=>{
      if(controller.signal.aborted)return;
      controller.abort();
      setConnection("connecting");
      setBoot(value=>value+1);
    };
    const retryWhenReady=()=>{
      // 首屏还没有运行订阅。重连只重做读握手，联网事件与定时器共享这次启动的取消信号。
      window.addEventListener("online",retryBoot,{once:true,signal:controller.signal});
      if(++bootAttempts.current<=5){
        retry=window.setTimeout(retryBoot,bootAttempts.current===1?700:3000);
        return true;
      }
      return false;
    };
    const revoke=()=>{
      // 网站已撤销当前绑定。只卸载网页和旧订阅，不能把退出账号当作停止本机任务。
      controller.abort();
      if(retry!==undefined)window.clearTimeout(retry);
      setRuntime(undefined);
      setRoot(undefined);
      setUser(undefined);
      setAccountOpen(false);
      setConnection("revoked");
    };
    window.addEventListener("natsum:pocket-access-lost",revoke);
    // 模型目录与账号状态独立加载。新安装没有供应商时仍可使用项目、设置和登录。
    void getWorkspaceInfo(controller.signal).then(async info => {
      let live: Runtime | undefined;
      try {
        const [settings,features]=await Promise.all([
          localValue<Preferences>("settings", {}),
          localValue<Record<string,string[]>>("gloom",{service:"runtime",method:"describe"}),
        ]);
        if (controller.signal.aborted) return;
        live = connectRuntime(info,settings,features);
        const sessionId = new URL(window.location.href).searchParams.get("session");
        if (sessionId) {
          try{await live.openSharedSession(sessionId);}
          catch(error){if(!controller.signal.aborted)toast(error instanceof Error?error.message:"会话无法打开");}
        }
      } catch (error) {
        live?.dispose();
        if(!controller.signal.aborted)setFailure(error instanceof Error?error.message:"工作区尚未就绪");
        if (!controller.signal.aborted) {
          setConnection("failed");
          retryWhenReady();
        }
        return;
      }
      if (controller.signal.aborted) { live?.dispose(); return; }
      bootAttempts.current = 0;
      setAccountEnabled(info.deeksuckEnabled === true);
      setRuntime(live);
      setRoot(info.root);
      setConnection("ready");
    }, error => {
      if (!controller.signal.aborted) {
        setFailure(error instanceof Error?error.message:"工作区不可用");
        if(error instanceof WorkspaceTransportError&&retryWhenReady())return;
        setConnection("disconnected");
      }
    });
    return () => {
      window.removeEventListener("natsum:pocket-access-lost",revoke);
      controller.abort();
      if(retry!==undefined)window.clearTimeout(retry);
    };
  }, [boot]);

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
  const teamTab=hasTeam && runtime && runtime.getView().mode.teamAvailable!==false;
  useEffect(()=>{
    if(!conversationStarted || (conversationView==="team" && !teamTab))setConversationView("conversation");
  },[conversationStarted,conversationView,teamTab]);
  const readSubagent = useCallback<ReadNatsumSubagent>(async (target,signal)=>{
    const {workspacePath,parentSessionId,childSessionId}=target;
    const parent=runtime?.getView();
    // An older turn may belong to a different executor than today's composer.
    const turn=parent?.turns.findLast(t=>t.tools?.some(tool=>isTeamCall(tool)&&tool.childSessionId===childSessionId));
    if(!runtime || runtime.info.root!==workspacePath || parent?.sessionId!==parentSessionId || !turn?.executor)
      throw Error("子会话不属于当前任务");
    type Rows = Awaited<ReturnType<ReadNatsumSubagent>>["rows"];
    const pages:Rows[]=[];
    let beforeRowId:number|undefined, revision:string|undefined;
    do {
      const response=await requestLocal("gloom",{service:"agent",method:"conversationRowsRangeV4",executor:turn.executor,
        args:[{workspacePath,parentSessionId,sessionId:childSessionId,limit:200,beforeRowId}]},AbortSignal.any([signal,AbortSignal.timeout(15000)]),workspacePath);
      const body=await response.json();
      if(!response.ok || !body?.value)throw serviceError(response.status,body?.error);
      const {rows,atLogEpoch,atRevision,atSeq,hasMore}=body.value as {rows:Rows;atLogEpoch:string;atRevision:number;atSeq:number;hasMore:boolean};
      const stamp=JSON.stringify([atLogEpoch,atRevision,atSeq]);
      if(revision && stamp!==revision)throw Object.assign(Error("子会话更新中"),{code:"subagent_not_ready"});
      revision=stamp;
      pages.push(rows);
      if(!hasMore)break;
      const next=rows[0]?.rowId;
      if(!Number.isSafeInteger(next)||next===undefined||next>=(beforeRowId??Infinity))throw Error("子会话分页游标无效");
      beforeRowId=next;
    } while(!signal.aborted);
    signal.throwIfAborted();
    const rows=pages.reverse().flat();
    const state=rows.findLast(r=>r.kind==="turnHeader")?.state;
    if(!state)throw Object.assign(Error("等待子任务开始"),{code:"subagent_not_ready"});
    return {sessionId:childSessionId,rows,phase:state==="failed"?"error":state};
  },[runtime]);
  if (connection === "connecting") return <div className="natsum-wait text-ui-base" role="status"><span className="natsum-connecting"/>正在连接本机工作区…</div>;
  if(connection==="revoked")
    return <OfflineStatus revoked message="网站登录或设备授权已失效" onRetry={()=>location.replace("/natsum/")}/>;
  if(connection==="failed"||connection==="disconnected")
    return <OfflineStatus message={failure} onRetry={()=>{bootAttempts.current=0;setFailure("");setConnection("connecting");setBoot(value=>value+1);}}/>;
  // Original Window Host attachments are only granted to the Electron renderer.
  // Local Web has a desktop layout too, so isDesktop alone cannot authorize sync.
  const desktopDevices = Boolean(runtime && window.__NATSUM_POCKET__ !== true &&
    typeof runtime.platform.requestSourceSettingsAttachment === "function" &&
    runtime.featureMethods.sourceServerManagement?.includes("getSnapshot"));
  const desktopSync = desktopDevices && Boolean(runtime &&
    ["skillSync","pluginSync","mcpSync","userConfigSync"].every(name =>
      ["listSyncItems","exportSyncItems","importSyncItems"].every(method => runtime.featureMethods[name]?.includes(method))) &&
    runtime.featureMethods.settingsSync?.includes("importSelected") &&
    runtime.featureMethods.deviceSyncState?.includes("getDeviceSyncStates"));
  const rootProps = {
    isDesktop: !!runtime && window.__NATSUM_POCKET__!==true,
    isMacDesktop: !mountedPocket() && isMacDesktop,
    isWindowsDesktop: !mountedPocket() && isWindowsDesktop,
    services: runtime?.services ?? (connection === "ready" ? servicesWithFiles : services), platform:runtime?.platform ?? platform, natsumOffline: true,
    initialWorkspaceAbsPath: root ?? offlineWorkspaceKey, restoreSession: false, allowOpenWorkspace: false,
    ...(window.__NATSUM_POCKET__===true && runtime ? {webRemoteControlWorkspaceSwitcher:runtime.mobileWorkspaceSwitcher,
      initialWebRemoteControlMobileNavigationIntent:"chat" as const,composerClientNamespace:"natsum-pocket"} : {}),
    allowRemoteWorkspace: desktopDevices, webRemoteControlFeatureEnabled: false,
  } as Parameters<typeof Root>[0];
  const projectTree = root && <DumpsWorkspaceTree key={fileRevision} root={root} service={fileService} onOpen={openFile}/>;
  // 运行记录按 DSH 方案拆为顶行 tab：轨迹/统计直接替换会话内容区，不再占用独立页面头部。
  const labels = english
    ? {conversation:"Chat",trajectory:"Trace",stats:"Stats",team:"Team"}
    : {conversation:"对话",trajectory:"轨迹",stats:"统计",team:"团队"};
  const conversationPage = conversationView !== "conversation" && runtime && conversationStarted && <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" aria-label={labels[conversationView]}>
    <div className="min-h-0 flex-1 overflow-auto"><DumpsNativeSlot kind={conversationView} className="h-full"/></div>
  </main>;
  const views = (["conversation","trajectory","stats","team"] as const).filter(id=>id!=="team"||teamTab);
  const conversationViewTabs = runtime && conversationStarted && <div className="flex min-w-0 items-center gap-0.5 [app-region:no-drag]" data-testid="natsum-conversation-view-tabs" role="tablist" aria-label={english ? "Conversation view" : "会话视图"}>
    {views.map((id,index)=>
      <button key={id} type="button" role="tab" aria-selected={conversationView===id} tabIndex={conversationView===id?0:-1}
        onKeyDown={event=>{
          const next = event.key==="ArrowLeft" ? (index+views.length-1)%views.length
            : event.key==="ArrowRight" ? (index+1)%views.length
            : event.key==="Home" ? 0 : event.key==="End" ? views.length-1 : undefined;
          if(next===undefined)return;
          event.preventDefault();
          event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
          setConversationView(views[next]!);
        }}
        data-testid={`natsum-view-tab-${id}`} data-active={conversationView===id?"true":undefined}
        onClick={()=>setConversationView(id)}
        className={"rounded-md px-2 py-1 text-ui-base transition-colors " + (conversationView===id ? "bg-surface-hover text-foreground" : "text-foreground-subtle hover:text-foreground")}>
        {labels[id]}
      </button>)}
  </div>;
  // 多智能体协作参考 DSH 放进模型选择下拉（footer 选项），不放会话 footer。
  const current=runtime?.getView();
  const workflowAvailable=runtime && kernelCapabilityAny(runtime,"workflow");
  const composerSessionActions=runtime && current ? [
    ...planActions(runtime),
    ...(knowledge.action?[knowledge.action]:[]),
    ...(workflowAvailable?[{id:"workflow",label:"工作流",onSelect:()=>window.dispatchEvent(new Event("natsum:open-workflows"))}]:[]),
  ]:undefined;
  const canDelegate=!!runtime&&current?.mode.teamAvailable!==false&&kernelCapabilityAny(runtime,"teams");
  const modelSelectionFooterActions = runtime && current && canDelegate ? [{
    key:"agent-team", label:"多智能体协作",
    tooltip:teamEnabled?"关闭智能体团队协作，停止共享任务工具与团队协调指令":"开启智能体团队协作",
    selected:teamEnabled,disabled:current.mode.locked,
    onSelect:()=>{void runtime.modes.change("team",{enabled:!teamEnabled},current.sessionId).then(error=>{if(error)toast(error);});},
  }] : undefined;
  const shell=<NatsumIntegration.Provider value={{
      readSubagent:runtime && !window.__NATSUM_POCKET__ ? readSubagent : undefined,
      renderSelectionSideChat:runtime ? (parentId,childId,onUnavailable,pane)=>
        <SelectionSideBinding key={childId} runtime={runtime} parentId={parentId} childId={childId}
          onUnavailable={onUnavailable}>{pane}</SelectionSideBinding> : undefined,
      username: user?.username,
      nativeGloomPlugins:runtime?.featureMethods.agent?.includes("listPlugins")===true,
      // 自动路由下 kernelCapability 取候选内核交集，个别候选内核没有 workflow 就会把
      // 设置页「工作流」标签误关；中枢能否打开看任一候选内核支持即可（运行时由实际
      // 执行的内核决定是否真跑），与＋菜单 composerSessionActions 同口径。
      workflowSupported:runtime ? kernelCapabilityAny(runtime,"workflow") : false,
      workflows:runtime && workflowAvailable ? workflowService(runtime.models.getWorkflowSelection,()=>runtime.getView().executor,()=>{
        const {mode}=runtime.getView();
        return mode.plan?.active ? "read-only" : mode.permissions?.currentValue ?? "read-only";
      }) : undefined,
      settingsAvailability:runtime ? {account:accountEnabled,mcp:kernelCapability(runtime,"mcp"),subagents:canDelegate,skill:kernelCapability(runtime,"skills"),commands:kernelCapability(runtime,"commands"),memory:kernelCapability(runtime,"memory"),browser:kernelCapability(runtime,"browserControl")&&typeof runtime.platform.browserViewAttachGuest==="function"&&typeof runtime.platform.onBrowserViewReady==="function",computerUse:kernelCapability(runtime,"computerUse"),hooks:kernelCapability(runtime,"hooks")||kernelCapability(runtime,"workspaceHooks")||current?.workspaceHooksPresent===true,remoteDevices:desktopDevices,dataSync:desktopSync,
        shares:accountEnabled&&["listManagedShares","revokeManagedShare","restoreManagedShare","deleteManagedShare"].every(method=>runtime.featureMethods.conversationShare?.includes(method)),
        worktrees:["listWorktrees","measureWorktree","removeWorktree","pruneWorktrees","onDidChangeWorktrees"].every(method=>runtime.featureMethods.managedWorktreeInventory?.includes(method))} : undefined,
      taskList: runtime?.windowControllerService,
      localProject:root ? {root,tree:projectTree} : undefined,
      openWorkspace:runtime ? openWorkspace : undefined,
      providerSettingsNative:runtime?.providerSettingsNative,
      conversationPage,
      conversationViewTabs,
      openTeam:teamTab?()=>setConversationView("team"):undefined,
      composerSessionActions,modelSelectionFooterActions,siteBilling,
      taskModeSupported:runtime&&current ? (mode,executor)=>Object.hasOwn(taskModeFeatures,mode)&&hasSessionFeature(runtime.info,
        executor??current.executor,executor?"standard":current.mode.preset??"standard",taskModeFeatures[mode]!) : undefined,
      terminal:runtime?.info.terminalEnabled && !runtime.featureMethods.terminal?.includes("create") ? <WorkspaceTerminal runtime={runtime}/> : undefined,
      changes:runtime && !runtime.featureMethods.git?.includes("getChanges") ? <DumpsNativeSlot kind="changes" onOpenFile={path=>openFile({path,type:"file"})}/> : undefined,
      composerPermission: runtime ? <AgentPermission runtime={runtime}/> : undefined,
      composerTools: runtime ? <SessionControls runtime={runtime}/> : undefined,
      // 对话框底部统计固定采用 DSH 底部统计（detailed）：计数·TPS＋总量胶囊＋可点开的「会话统计」弹窗。
      composerStats: runtime ? <DumpsComposerStats chat={runtime.chat} mode={chatPrefs.performanceUsage} catalog={runtime.catalog}/> : undefined,
      chatPresentation: {...getDumpsPresentationPolicy(chatPrefs), workDisclosure, performanceUsage: chatPrefs.performanceUsage}, ...sessionUsage(runtime),
      showAccount: accountEnabled ? () => setAccountOpen(true) : undefined,
      settings: runtime ? section => settingsFor(runtime, section) : undefined,
      ccSwitch: ccSwitchService,
      desktopStorage: mountedPocket() || !isWindowsDesktop ? undefined : window.__NATSUM_STORAGE__,
      computerControl: mountedPocket() || !(isWindowsDesktop || isMacDesktop) ? undefined : computerControl,
      browserResearch: mountedPocket() ? undefined : browserResearch,
      // 本机供应商面板（oMLX/DeekSuck＋自动路由）内嵌进原生模型设置分区，合成单一组件。
      localModelProviders: runtime ? <LocalModels runtime={runtime}/> : undefined,
    }}>
    {knowledge.dialog}
    {accountEnabled && <AccountDialog open={accountOpen} onOpenChange={setAccountOpen} user={user} onUser={setUser} onChanged={accountChanged} runtime={runtime}/>}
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
