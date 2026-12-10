import type {IPlatformService, SaveFileRequest, SaveFileResult} from "@gloom/shared";
import {resolveLocaleFromLanguageTag} from "@gloom/shared";
import {localValue} from "./natsum-chat.js";

type NativePort={invoke(method:string,args?:unknown[]):Promise<unknown>};
declare global {interface Window {
  __NATSUM_NATIVE_PORT__?:NativePort;
  __NATSUM_NATIVE_DEVICE_ID__?:string;
}}
export class NatsumPlatformUnavailable extends Error {
  constructor(method:string){super(`当前 Natsum 宿主未提供此平台能力：${method}`);this.name="NatsumPlatformUnavailable";}
}
const unavailable=(method:string)=>async(..._args:unknown[]):Promise<never>=>{throw new NatsumPlatformUnavailable(method);};
const bytesToBase64=(data:Uint8Array)=>{
  let text="";
  for(let i=0;i<data.length;i+=32768)text+=String.fromCharCode(...data.subarray(i,i+32768));
  return btoa(text);
};
const decodeBytes=(value:string)=>Uint8Array.from(atob(value),character=>character.charCodeAt(0)).buffer;

/** Preserve the original contract. AppKit is only exposed in its own main WK page.
 * The web/Pocket host cannot open a desktop picker on a different device.
 * Native kernel/conversation/provider authorities remain outside this platform.
 */
export function createNatsumNativePlatform(base:IPlatformService):IPlatformService {
  const port=window.__NATSUM_NATIVE_PORT__;
  const native=<T>(method:string,args:unknown[]=[]):Promise<T>=>{
    if(!port)return Promise.reject(new NatsumPlatformUnavailable(method));
    return port.invoke(method,args) as Promise<T>;
  };
  const backend=<T>(method:string,args:unknown[]=[]):Promise<T>=>localValue<T>("platform",{method,args});
  // Every disposer removes a real event listener. Native emits these events from
  // AppKit notifications/commands; no empty callbacks are used as subscriptions.
  const subscribe=<T>(name:string,handler:(value:T)=>void)=>{
    const listener=(event:Event)=>{const detail=(event as CustomEvent<{name:string;value:T}>).detail;if(detail?.name===name)handler(detail.value);};
    window.addEventListener("natsum:native-event",listener);
    return ()=>window.removeEventListener("natsum:native-event",listener);
  };
  const report=(error:unknown)=>window.dispatchEvent(new CustomEvent("natsum:platform-error",{detail:{message:error instanceof Error?error.message:String(error)}}));
  const action=(method:string,args:unknown[]=[]):void=>{void native(method,args).catch(report);};
  const platform:IPlatformService={...base,
    canSelectFilePath:!!port,canOpenLocalFiles:!!port,
    isLocalDevelopmentRuntime:import.meta.env?.DEV===true,
    selectDirectory:()=>native("selectDirectory"),
    selectDirectories:port?()=>native("selectDirectories"):undefined,
    selectFile:()=>native("selectFile"),selectFiles:()=>native("selectFiles"),
    // Browser File does not reveal a real absolute path. Omit this optional port
    // rather than claim Electron's preload File mapping exists in WKWebView.
    getPathForFile:undefined,
    createTempTextAttachment:payload=>backend("createTempTextAttachment",[payload]),
    materializeWorkflowArtifactFile:payload=>backend("materializeWorkflowArtifactFile",[{...payload,bytes:undefined,dataBase64:bytesToBase64(payload.bytes)}]),
    getDesktopSessionActivity:()=>backend("getDesktopSessionActivity"),
    isDockerAvailable:()=>backend("isDockerAvailable"),
    listDockerContainers:()=>backend("listDockerContainers"),
    listWSLDistros:()=>backend("listWSLDistros"),
    listSSHConfigAliases:()=>backend("listSSHConfigAliases"),
    activateOrSetWorkspace:path=>native("activateOrSetWorkspace",[path]),
    syncWindowTabs:paths=>{if(port)action("syncWindowTabs",[paths]);},
    syncActiveTaskSession:session=>{if(port)action("syncActiveTaskSession",[session]);},
    executeDesktopCommand:command=>native("executeDesktopCommand",[command]),
    getDeviceId:()=>port&&window.__NATSUM_NATIVE_DEVICE_ID__?window.__NATSUM_NATIVE_DEVICE_ID__:base.getDeviceId(),
    getSystemLanguageTag:port?()=>native("getSystemLanguageTag"):async()=>navigator.language,
    getSystemLocale:async()=>resolveLocaleFromLanguageTag(port?await native<string>("getSystemLocale"):navigator.language),
    getApplicationIcon:port?request=>native("getApplicationIcon",[request]):undefined,
    getInstalledEditors:file=>native("getInstalledEditors",file?[file]:[]),
    getFileApplications:port?target=>native("getFileApplications",[target]):undefined,
    openFileWithApplication:port?(applicationId,target)=>native("openFileWithApplication",[applicationId,target]):undefined,
    openInEditor:(id,path,options)=>native("openInEditor",[id,path,...(options?[options]:[])]),
    openInFileManager:port?path=>native("openInFileManager",[path]):base.openInFileManager,
    openExternalFile:port?path=>native("openExternalFile",[path]):base.openExternalFile,
    openExternal:port?url=>action("openExternal",[url]):base.openExternal,
    setTitleBarTheme:theme=>native("setTitleBarTheme",[theme]),
    setApplicationLocale:async locale=>{
      const current=await localValue<{revision:number}>("settings",{});
      try{await localValue("settings",{expectedRevision:current.revision,patch:{"gloom.locale":locale}});}
      catch{
        // 启动期并发写设置会触发 REVISION_CONFLICT；重读最新 revision 再试一次，仍失败则忽略（native 侧仍会生效）。
        try{const next=await localValue<{revision:number}>("settings",{});await localValue("settings",{expectedRevision:next.revision,patch:{"gloom.locale":locale}});}catch{}
      }
      if(port)await native("setApplicationLocale",[locale]);
    },
    notifyRendererReady:()=>{if(port)action("notifyRendererReady");},
    syncWindowUnreadCount:count=>{if(port)action("syncWindowUnreadCount",[count]);},
    getDesktopWindowChromeState:port?()=>native("getDesktopWindowChromeState"):undefined,
    getDesktopZoomLevel:port?()=>native("getDesktopZoomLevel"):undefined,
    onDesktopWindowChromeStateChanged:port?handler=>subscribe("onDesktopWindowChromeStateChanged",handler):undefined,
    onDesktopZoomLevelChanged:port?handler=>subscribe("onDesktopZoomLevelChanged",handler):undefined,
    onApplicationLocaleChanged:port?handler=>subscribe("onApplicationLocaleChanged",handler):undefined,
    onWindowFullscreenChanged:handler=>subscribe("onWindowFullscreenChanged",handler),
    onFocusTab:handler=>subscribe("onFocusTab",handler),
    onNewTab:handler=>subscribe("onNewTab",handler),
    onTaskNotificationClick:handler=>subscribe("onTaskNotificationClick",handler),
    onNewTask:handler=>subscribe("onNewTask",handler),
    onOpenWorkspace:handler=>subscribe("onOpenWorkspace",handler),
    onCloseActiveContextRequest:handler=>subscribe("onCloseActiveContextRequest",handler),
    // No updater is bundled. The state accurately disables its entry points;
    // actions reject instead of pretending a download/install succeeded.
    getUpdateState:async()=>({kind:"idle",enabled:false}),
    downloadUpdate:unavailable("downloadUpdate"),cancelUpdateDownload:unavailable("cancelUpdateDownload"),
    quitAndInstallUpdate:unavailable("quitAndInstallUpdate"),skipUpdateVersion:unavailable("skipUpdateVersion"),
    acknowledgePostUpdateReleaseNotes:unavailable("acknowledgePostUpdateReleaseNotes"),
    updateDataBaseDir:unavailable("updateDataBaseDir"),
  };
  if(port){
    platform.saveFile=async(payload:SaveFileRequest):Promise<SaveFileResult>=>{
      let data=payload.data;
      if(!data){
        if(typeof payload.sourceUrl!=="string")throw new Error("缺少下载内容");
        const url=new URL(payload.sourceUrl,window.location.href);
        if(!["http:","https:","blob:","data:"].includes(url.protocol))throw new Error("不支持此下载地址");
        const response=await fetch(url.href,{signal:AbortSignal.timeout(30000)});
        if(!response.ok)throw new Error("下载文件失败");
        if(Number(response.headers.get("content-length"))>50*1024*1024)throw new Error("文件超过50MiB");
        const chunks:Uint8Array[]=[];let size=0;
        const reader=response.body?.getReader();
        if(!reader)throw new Error("文件没有可读内容");
        try{for(;;){const next=await reader.read();if(next.done)break;size+=next.value.length;if(size>50*1024*1024)throw new Error("文件超过50MiB");chunks.push(next.value);}}
        finally{await reader.cancel().catch(()=>{});}
        const joined=new Uint8Array(size);let offset=0;for(const chunk of chunks){joined.set(chunk,offset);offset+=chunk.length;}data=joined.buffer;
      }
      if(data.byteLength>50*1024*1024)throw new Error("文件超过50MiB");
      return native("saveFile",[{suggestedName:payload.suggestedName,dataBase64:bytesToBase64(new Uint8Array(data))}]);
    };
    platform.printPageToPdf=async()=>{
      const result=await native<{success:boolean;dataBase64?:string;error?:string}>("printPageToPdf");
      const {dataBase64,...metadata}=result;
      return {...metadata,...(result.success&&dataBase64?{data:decodeBytes(dataBase64)}:{})};
    };
    platform.captureWindowScreenshot=()=>native("captureWindowScreenshot");
    platform.showTaskNotification=payload=>{if(!document.hasFocus())action("showTaskNotification",[payload]);};
    platform.microphone={
      ensureAccess:()=>native("microphone.ensureAccess"),
      resetAccess:()=>native("microphone.resetAccess"),
      openSettings:target=>native("microphone.openSettings",[target]),
    };

  }
  return platform;
}
