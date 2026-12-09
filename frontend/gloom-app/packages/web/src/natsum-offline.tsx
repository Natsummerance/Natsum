import {localAccountServices} from "./natsum-local-services.js";
import { Button } from "../../ui/src/components/ui/button.js";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../../ui/src/components/ui/tabs.js";
import { SessionControls, SessionInline, type InlineTool } from "./natsum-session-controls.js";
import { AgentPermission, CurrentApproval } from "./natsum-agent-controls.js";
import { DumpsComposerStats } from "@natsum/dumps-performance";
import "core-js/stable/array/to-sorted";
import "core-js/stable/array/to-reversed";
import "core-js/stable/object/group-by";
import { useSyncExternalStore, useEffect, useRef, useState, type ComponentType } from "react";
import { createRoot } from "react-dom/client";
import { AppErrorBoundary, GloomIntlProvider, Root } from "@gloom/ui";
import * as sidebar from "../../ui/src/project-sidebar/index.js";
import { DumpsWorkspaceTree } from "@natsum/dumps-workspace";
import { NatsumIntegration } from "../../ui/src/NatsumIntegration.js";
import { AccountDialog } from "./natsum-account.js";
import type { DeekSuckUser } from "./deeksuck/login.js";
import { NativeDumpsProvider, DumpsNativeSlot } from "./natsum-native-dumps-host.js";
import { AttachText, WorkspaceTerminal } from "./natsum-plugins.js";
import { createPreferences, type Preferences } from "./natsum-preferences.js";
import { getDumpsPresentationPolicy } from "@natsum/dumps-settings";
import { chatPreferences, settingsFor } from "./natsum-settings.js";
import { createWebPlatform } from "./platform/index.js";
import { createNatsumOfflineServices, NatsumDisconnectedError } from "./natsum-offline-services.js";
import { fileService, getWorkspaceInfo, subscribeFileServiceDisconnect, type WorkspaceInfo } from "./natsum-files.js";
import { createNatsumModelService, type NatsumModel } from "./natsum-model-service.js";
import { createChat, localValue, requestLocal } from "./natsum-chat.js";
import { NatsumConversation } from "../../ui/src/v4/NatsumConversation.js";
import "./styles.css";
import "./natsum-offline.css";

const services = createNatsumOfflineServices();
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

// Disconnected preview must not send the user to an upstream product or OAuth page.
document.addEventListener("click", (event) => {
  const anchor = event.target instanceof Element ? event.target.closest("a[href]") : null;
  if (!(anchor instanceof HTMLAnchorElement)) return;
  try {
    const target = new URL(anchor.href, window.location.href);
    if (target.origin === window.location.origin && ["http:", "https:"].includes(target.protocol)) return;
  } catch { /* Invalid targets are blocked as well. */ }
  event.preventDefault();
  event.stopImmediatePropagation();
}, true);

// Internal presentation key only: not a real path, project, or persisted session.
const offlineWorkspaceKey = "natsum://未连接";
type Preview = { status: "disconnected" | "idle" | "loading" } | { status: "error"; message: string }
  | { status: "ready"; path: string; text: string; pages: {offset: number; text: string; lines: number}[]; eof: boolean };
// The reference UI's generated declarations may lag its source; this matches
// the source's NatsumDumpsTextPreviewState until the upstream project is rebuilt.
const TextPreview = (sidebar as unknown as {NatsumDumpsTextPreview: ComponentType<{state: Preview}>}).NatsumDumpsTextPreview;

type Model = NatsumModel & {engine?: string; loading?: boolean; contextWindow?: number; maxOutputTokens?: number; acceleration?: Record<string, unknown>};
function connectRuntime(info: WorkspaceInfo, catalog: Model[], initial: Preferences) {
  const models = createNatsumModelService(catalog);
  const preferences = createPreferences(initial);
  const runtime = createChat(info, models);
  const local = {
    ...localAccountServices(preferences),
    settingService: preferences.settingService,
    modelSelectionService: models.modelSelectionService,
    providerSettingsService: models.providerSettingsService,
    projectService: runtime.projectService,
    broadcastService: new Proxy(services.broadcastService, {
      get: (target, key) => key === "onMessage" ? runtime.onMessage : Reflect.get(target, key),
    }),
  };
  const connected = new Proxy(servicesWithFiles, {
    get: (target, key) => Object.hasOwn(local, key) ? Reflect.get(local, key) : Reflect.get(target, key),
  });
  return { ...runtime, services: connected, models, catalog, preferences, info,
    async refreshModels() {
      const [next,status] = await Promise.all([localValue<{models: Model[]}>("models", {}),getWorkspaceInfo()]);
      Object.assign(info,status);
      models.updateModels(next.models);
      catalog.splice(0, catalog.length, ...next.models);
      runtime.publish();
    },
  };
}
export type Runtime = ReturnType<typeof connectRuntime>;
const noEvents = () => () => {};
const emptyPreferences = () => undefined;

function NatsumApp() {
  const [user, setUser] = useState<DeekSuckUser>();
  const [accountOpen, setAccountOpen] = useState(false);
  const [accountEnabled, setAccountEnabled] = useState(false);
  const [runtime, setRuntime] = useState<Runtime>();
  const [page,setPage] = useState<"records"|"file"|null>(null);
  const [tool,setTool] = useState<InlineTool>(null);
  const sessionId = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents,()=>runtime?.getView().sessionId);
  useEffect(()=>{setPage(null);setTool(null);},[sessionId]);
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
  const [root, setRoot] = useState<string>();
  const [connection, setConnection] = useState<"disconnected" | "connecting" | "ready">(
    import.meta.env.VITE_NATSUM_FILES_ENABLED ? "connecting" : "disconnected",
  );
  const fileRevision = useSyncExternalStore(runtime?.chat.subscribe ?? noEvents, () => runtime?.getView().fileRevision ?? 0);
  const [preview, setPreview] = useState<Preview>({status: "disconnected"});
  const [truncated, setTruncated] = useState(false);
  const readGeneration = useRef(0);
  useEffect(() => {
    if (fileRevision) {
      readGeneration.current++;
      setPreview({status: "idle"});
      setTruncated(false);
    }
  }, [fileRevision]);
  useEffect(() => subscribeFileServiceDisconnect(() => {
    readGeneration.current++;
    setRoot(undefined);
    setRuntime(undefined);
    setPreview({status: "disconnected"});
    setConnection("disconnected");
  }), []);
  useEffect(() => {
    if (!import.meta.env.VITE_NATSUM_FILES_ENABLED) return;
    const controller = new AbortController();
    void getWorkspaceInfo(controller.signal).then(async info => {
      let live: Runtime | undefined;
      if (info.omlxEnabled) {
        const [catalog, settings] = await Promise.allSettled([
          requestLocal("models", {}, AbortSignal.any([controller.signal, AbortSignal.timeout(8000)])).then(async response => {
            if (!response.ok) return [];
            return (await response.json()).value.models as Model[];
          }),
          localValue<Preferences>("settings", {}),
        ]);
        if (controller.signal.aborted) return;
        if (settings.status === "fulfilled") {
          live = connectRuntime(info, catalog.status === "fulfilled" ? catalog.value : [], settings.value);
        }
      }
      if (controller.signal.aborted) { live?.dispose(); return; }
      setAccountEnabled(info.deeksuckEnabled === true);
      setRuntime(live);
      setRoot(info.root);
      setPreview({status: "idle"});
      setConnection("ready");
    }, () => {
      if (!controller.signal.aborted) setConnection("disconnected");
    });
    return () => { controller.abort(); };
  }, []);

  const openFile = (entry: {path: string; type: "file" | "directory"}) => {
    if (entry.type !== "file" || connection !== "ready") return;
    setPage("file");
    const generation = ++readGeneration.current;
    setPreview({status: "loading"});
    setTruncated(false);
    void fileService.readTextFile({path: entry.path}).then(result => {
      if (generation !== readGeneration.current) return;
      if (result.isBinary) { setPreview({status: "error", message: "该文件是二进制文件，无法显示为文本"}); return; }
      const lines = result.content.length === 0 ? 0 : result.content.split("\n").length;
      setPreview({status: "ready", path: result.path, text: result.content,
        pages: [{offset: 1, text: result.content, lines}], eof: !result.truncated});
      setTruncated(result.truncated);
    }, reason => {
      if (generation === readGeneration.current) setPreview({status: "error", message: reason instanceof Error ? reason.message : String(reason)});
    });
  };
  if (connection === "connecting") return <div className="natsum-wait" role="status">正在连接本机工作区…</div>;
  const rootProps = {
    isMacDesktop: window.__NATSUM_MAC_DESKTOP__ === true,
    services: runtime?.services ?? (connection === "ready" ? servicesWithFiles : services), platform, natsumOffline: true,
    initialWorkspaceAbsPath: root ?? offlineWorkspaceKey, restoreSession: false, allowOpenWorkspace: false,
    allowRemoteWorkspace: false, webRemoteControlFeatureEnabled: false,
  } as Parameters<typeof Root>[0];
  const projectTree = root && <DumpsWorkspaceTree key={fileRevision} root={root} service={fileService} onOpen={openFile}/>;
  const conversationPage = page && runtime && <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" aria-label={page==="records"?"运行记录":"文件预览"}>
    <header className="flex items-center gap-3 border-b border-border p-2">
      <Button variant="ghost" size="sm" onClick={()=>setPage(null)}>返回会话</Button>
      <h2 className="text-ui-base font-medium">{page==="records"?"运行记录":preview.status==="ready"?preview.path:"文件预览"}</h2>
      {page==="file" && preview.status==="ready" && !truncated && <AttachText runtime={runtime} path={preview.path}/>}
    </header>
    <div className="min-h-0 flex-1 overflow-auto">{page==="records"?<Tabs defaultValue="trajectory" className="h-full">
      <TabsList aria-label="运行记录视图"><TabsTrigger value="trajectory">运行轨迹</TabsTrigger><TabsTrigger value="timeline">工具时间线</TabsTrigger><TabsTrigger value="stats">统计</TabsTrigger></TabsList>
      {(["trajectory","timeline","stats"] as const).map(kind=><TabsContent key={kind} value={kind} className="min-h-0 flex-1 overflow-auto"><DumpsNativeSlot kind={kind} className="h-full"/></TabsContent>)}
    </Tabs>:<><TextPreview state={preview}/>{truncated && <p>文件较大，仅显示已读取的开头部分。</p>}</>}</div>
  </main>;
  const shell=<NatsumIntegration.Provider value={{
      username: user?.username,
      taskList: runtime?.windowControllerService,
      localProject:root ? {root,tree:projectTree} : undefined,
      conversationPage,
      conversationInline:runtime ? <SessionInline key={sessionId} runtime={runtime} tool={tool} close={()=>setTool(null)}/> : undefined,
      terminal:runtime?.info.terminalEnabled ? <WorkspaceTerminal runtime={runtime}/> : undefined,
      changes:runtime ? <DumpsNativeSlot kind="changes" onOpenFile={path=>openFile({path,type:"file"})}/> : undefined,
      composerPermission: runtime ? <AgentPermission runtime={runtime}/> : undefined,
      composerTools: runtime ? <SessionControls runtime={runtime} inline={tool} toggle={setTool} records={()=>setPage("records")}/> : undefined,
      composerStats: runtime ? <DumpsComposerStats chat={runtime.chat} mode={chatPrefs.performanceUsage} catalog={runtime.catalog}/> : undefined,
      chatPresentation: {...getDumpsPresentationPolicy(chatPrefs), performanceUsage: chatPrefs.performanceUsage}, turnUsage,
      showAccount: accountEnabled ? () => setAccountOpen(true) : undefined,
      settings: runtime ? section => settingsFor(runtime, section) : undefined,
    }}>
    {runtime && <CurrentApproval runtime={runtime}/>}
    {accountEnabled && <AccountDialog open={accountOpen} onOpenChange={setAccountOpen} user={user} onUser={setUser}/>}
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
