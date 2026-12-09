import { PanelRightOpen } from "lucide-react";
import { Button } from "../../ui/src/components/ui/button.js";
import { ExecutorOptions } from "./natsum-executor-options.js";
import { AgentControls, AgentPermission, CurrentApproval } from "./natsum-agent-controls.js";
import { DumpsComposerStats } from "@natsum/dumps-performance";
import { Select, SelectContent, SelectTrigger, SelectValue } from "../../ui/src/components/ui/select.js";
import { NatsumWorkflowPanel } from "./natsum-workflow-panel.js";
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
import { GloomAppLogo } from "../../ui/src/components/mobile-ui/GloomAppLogo.js";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../../ui/src/components/ui/tabs.js";
import { AttachText, SessionTools, WorkspaceTerminal, MountedPlugins, usePlugins } from "./natsum-plugins.js";
import { createPreferences, type Preferences } from "./natsum-preferences.js";
import { getDumpsPresentationPolicy } from "@natsum/dumps-settings";
import { chatPreferences, engineName, formatTokens, settingsFor, LocalModels } from "./natsum-settings.js";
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
      const next = await localValue<{models: Model[]}>("models", {});
      models.updateModels(next.models);
      catalog.splice(0, catalog.length, ...next.models);
      runtime.publish();
    },
  };
}
export type Runtime = ReturnType<typeof connectRuntime>;
type DockId = "workflow"|"activity"|"team"|"files"|"terminal"|"models";
function ModelStatus({runtime,open}: {runtime:Runtime;open:(id:DockId)=>void}) {
  const view = useSyncExternalStore(runtime.chat.subscribe, runtime.getView);
  const selection = runtime.models.getSelection();
  const last = view.turns.at(-1);
  const model = runtime.catalog.find(m => m.id === selection?.id);

  return <div className="natsum-runtime" data-testid="natsum-runtime">
    <div className="natsum-runtime-brand">
      <span className="natsum-wordmark"><GloomAppLogo className="size-4"/>Natsum</span>
    </div>
    <Select value={view.executor} onValueChange={runtime.selectExecutor} disabled={view.phase === "running"}>
      <SelectTrigger aria-label="选择执行器" data-testid="natsum-executor" size="sm" variant="ghost">
        <SelectValue/>
      </SelectTrigger>
      <SelectContent>
        <ExecutorOptions executors={runtime.info.executors}/>
      </SelectContent>
    </Select>
    {last?.executor && view.executor === "auto" && <span data-testid="natsum-routed">{runtime.info.executors?.find(item => item.id === last.executor)?.name ?? last.executor}</span>}
    <button type="button" className="natsum-engine" data-testid="natsum-engine" onClick={()=>open("models")}>
      <i data-ready={model?.loaded}/>oMLX{model?.engine && model.engine!=="oMLX" ? " / "+engineName(model.engine) : ""}
    </button>
    <span className="natsum-model" title={model?.id}>{model ? model.name : "选择本机模型"}</span>
    {model && !model.loaded && <span>未驻留，请在 oMLX 加载</span>}
    {model?.contextWindow && <span>上下文 {formatTokens(model.contextWindow)}</span>}
    {selection?.effort && <span data-testid="natsum-effort">{selection.effort}</span>}
    {view.selectedFile && <button onClick={() => runtime.attach()}>移除 {view.selectedFile.split("/").pop()} ×</button>}
    <Button type="button" variant="ghost" size="icon-sm" className="ml-auto" data-testid="natsum-tools-open"
      aria-label="工作区工具" title="工作区工具" onClick={()=>open("activity")}><PanelRightOpen className="size-4"/></Button>
  </div>;
}

function EnabledFiles({runtime,children}:{runtime:Runtime;children:React.ReactNode}) {
  const enabled=usePlugins(runtime);
  return enabled["ui-sidebar-files"]?<><MountedPlugins runtime={runtime} ids="ui-sidebar-files"/>{children}</>:<p>文件浏览已在插件设置中关闭。</p>;
}
function WorkflowDock({runtime}:{runtime:Runtime}) {
  const view=useSyncExternalStore(runtime.chat.subscribe,runtime.getView);
  return <NatsumWorkflowPanel chat={runtime.chat} workspace={runtime.info.root} selection={runtime.models.getSelection()} executor={view.executor}/>;
}
function ActivityDock({runtime,section,onSection}:{runtime:Runtime;section:string;onSection:(v:string)=>void}) {
  return <Tabs value={section} onValueChange={onSection} className="natsum-inline-tabs">
    <TabsList aria-label="会话工具">
      <TabsTrigger value="session">模式与轨迹</TabsTrigger>
      <TabsTrigger value="tools">工具时间线</TabsTrigger>
    </TabsList>
    <TabsContent value="session"><SessionTools runtime={runtime}/></TabsContent>
    <TabsContent value="tools"><DumpsNativeSlot kind="timeline"/></TabsContent>
  </Tabs>;
}
const noEvents = () => () => {};
const emptyPreferences = () => undefined;

function NatsumApp() {
  const [user, setUser] = useState<DeekSuckUser>();
  const [accountOpen, setAccountOpen] = useState(false);
  const [accountEnabled, setAccountEnabled] = useState(false);
  const [runtime, setRuntime] = useState<Runtime>();
  const [fileTab,setFileTab]=useState("files");
  const [activityTab,setActivityTab]=useState("session");
  const [dockState,setDockState]=useState<{active:string|null;openPanels:string[]}>({active:null,openPanels:[]});
  const openDock=(id:string)=>setDockState(prev=>({active:id,openPanels:prev.openPanels.includes(id)?prev.openPanels:[...prev.openPanels,id]}));
  const closeDock=(id:string)=>setDockState(prev=>{
    const openPanels=prev.openPanels.filter(key=>key!==id);
    return {active:prev.active===id?openPanels.at(-1)??null:prev.active,openPanels};
  });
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
    return () => { controller.abort(); readGeneration.current++; };
  }, []);

  const openFile = (entry: {path: string; type: "file" | "directory"}) => {
    if (entry.type !== "file" || connection !== "ready") return;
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
    services: runtime?.services ?? (connection === "ready" ? servicesWithFiles : services), platform, natsumOffline: true,
    initialWorkspaceAbsPath: root ?? offlineWorkspaceKey, restoreSession: false, allowOpenWorkspace: false,
    allowRemoteWorkspace: false, webRemoteControlFeatureEnabled: false,
  } as Parameters<typeof Root>[0];
  const files = <>
    <DumpsWorkspaceTree key={fileRevision} root={root} service={root ? fileService : undefined} onOpen={openFile} />
    {root && <div className="natsum-file-preview">
      {runtime && preview.status === "ready" && !truncated && <AttachText runtime={runtime} path={preview.path}/>}
      <TextPreview state={preview} />{truncated && <p role="status">文件较大，仅显示已读取的开头部分。</p>}
    </div>}
  </>;
  const panels=runtime ? [
    {id:"workflow",title:"工作流",content:<WorkflowDock runtime={runtime}/>},
    {id:"team",title:"团队协作",content:<DumpsNativeSlot kind="team"/>},
    {id:"activity",title:"运行记录",content:<ActivityDock runtime={runtime} section={activityTab} onSection={setActivityTab}/>},
    {id:"files",title:"工作区",content:<Tabs value={fileTab} onValueChange={setFileTab} className="natsum-inline-tabs">
      <TabsList aria-label="工作区工具"><TabsTrigger value="files">文件</TabsTrigger><TabsTrigger value="changes">变更</TabsTrigger></TabsList>
      <TabsContent value="files"><EnabledFiles runtime={runtime}>{files}</EnabledFiles></TabsContent>
      <TabsContent value="changes"><DumpsNativeSlot kind="tools" onOpenFile={path=>{setFileTab("files");openFile({path,type:"file"});}}/></TabsContent>
    </Tabs>},
    ...(runtime.info.terminalEnabled?[{id:"terminal",title:"终端",content:<WorkspaceTerminal runtime={runtime}/>}]:[]),
    {id:"models",title:"本机模型",content:<LocalModels runtime={runtime}/>},
  ]:[{id:"files",title:"工作区",content:<div className="p-3">{files}</div>}];
  const shell=<NatsumIntegration.Provider value={{
      username: user?.username,
      taskList: runtime?.windowControllerService,
      dock:{...dockState,panels,onOpen:openDock,onClose:closeDock},
      runtimeStatus:runtime?<ModelStatus runtime={runtime} open={openDock}/>:<div className="natsum-runtime justify-end">
        <Button type="button" variant="ghost" size="icon-sm" data-testid="natsum-files-open" aria-label="工作区文件"
          aria-pressed={dockState.active==="files"} title="工作区文件" onClick={()=>openDock("files")}><PanelRightOpen className="size-4"/></Button>
      </div>,
      composerPermission: runtime ? <AgentPermission runtime={runtime}/> : undefined,
      composerTools: runtime ? <AgentControls runtime={runtime} onOpenActivity={()=>{setActivityTab("tools");openDock("activity");}}/> : undefined,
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
