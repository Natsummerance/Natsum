// Pocket 的浏览器和工作区可能运行在不同系统。始终按服务返回的路径格式解析。
const driveRoot = /^[A-Za-z]:[\\/]/;
export function isWorkspaceRoot(value: unknown): value is string {
  if (typeof value !== "string" || !value || value.includes("\0")) return false;
  if (value.startsWith("/")) return !value.startsWith("//") && !value.split("/").includes("..");
  return driveRoot.test(value) && !value.slice(2).includes(":") && !value.split(/[\\/]/).includes("..");
}

// 文件面板使用相对路径。实际授权和符号链接检查由服务端保留的目录句柄执行。
export function workspaceChild(root: string, raw: string): string | undefined {
  if (!isWorkspaceRoot(root) || raw.includes("\0")) return;
  const windows = driveRoot.test(root);
  const path = windows ? raw.replaceAll("\\", "/") : raw;
  if (path.split("/").includes("..")) return;
  const absolute = path.startsWith("/") || driveRoot.test(path);
  if (absolute && (!isWorkspaceRoot(path) || windows !== driveRoot.test(path))) return;
  if (windows && path.slice(absolute ? 2 : 0).includes(":")) return;
  const base = (windows ? root.replaceAll("\\", "/") : root).replace(/\/+$/, "");
  if (absolute) {
    const equal = (a:string,b:string) => windows ? a.toLowerCase() === b.toLowerCase() : a===b;
    if (equal(path,base)) return "";
    if (!equal(path.slice(0,base.length+1),base+"/")) return;
  }
  return (absolute ? path.slice(base.length+1) : path).split("/").filter(part=>part && part!==".").join("/");
}

// 每个页面固定自己的工作区，不能靠修改服务端全局根让另一台客户端切错目录。
export function selectedWorkspace(): string | undefined {
  // Node 测试环境没有 window：与 natsumPath 同口径降级为「无工作区头」。
  if (typeof window === "undefined") return undefined;
  const root = new URL(window.location.href).searchParams.get("workspace");
  return isWorkspaceRoot(root) ? root : undefined;
}

export function workspaceHeaders(root = selectedWorkspace()): Record<string, string> {
  return root ? {"X-Natsum-Workspace": encodeURIComponent(root)} : {};
}

export function workspaceNavigationUrl(root: string, sessionId?: string): string {
  const url = new URL(window.location.href);
  url.searchParams.set("workspace", root);
  if (sessionId) url.searchParams.set("session", sessionId);
  else url.searchParams.delete("session");
  return url.href;
}

export function serviceError(status:number, error?:{message?:string;code?:string;details?:unknown;data?:unknown}) {
  return Object.assign(new Error(error?.message ?? "本机服务返回无效响应"),
    {status,code:error?.code,details:error?.details??error?.data});
}

const endpoint = "/natsum-files/v1/natsum/";
export function natsumPath(path:string):string {
  const base=typeof window!=="undefined" ? window.__NATSUM_BASE_PATH__ : undefined;
  // 网站挂载只接受同源目录，不能把私有工作区请求发到外部地址。
  const prefix=base && /^\/(?:[A-Za-z0-9_-]+\/)*$/.test(base) ? base : "/";
  return prefix+path.replace(/^\/+/,"");
}
export function natsumCredentials():RequestCredentials {
  // 本机 DeekSuck 账号与 Pocket 设备凭据均使用 HttpOnly Cookie；接口路径始终限定同源。
  return "same-origin";
}
// Gloom 首屏会同时加载多个面板。只限制明确的独立查询，写入、事件登记、运行和权限操作直通。
const paneQueries = new Set([
  "clientConfig.getSnapshot", "commands.list", "file.searchWorkspaceFiles", "hooks.loadHooks",
  "managedWorktree.listCreations", "onboardingRecord.getLatestEntry", "pluginManagement.getPluginReferenceCatalog",
  "project.readProjects", "project.readTree", "providerSettings.getView", "remoteProject.readDirectory",
  "session.readWorkspacePresentation", "setting.get", "skills.list", "subagents.list", "system.info",
  "taskGroup.read", "tasks.getWorkspaceProviderConfigFile", "tasks.listTaskMetas", "windowController.listTaskList",
]);
const readQueue: Array<() => void> = [];
let activeReads = 0;
export async function pocketQuery<T>(service:string, method:string, signal:AbortSignal|undefined, run:()=>Promise<T>):Promise<T> {
  if (!paneQueries.has(service+"."+method)) return run();
  signal?.throwIfAborted();
  if (activeReads<3) activeReads++;
  else await new Promise<void>((resolve,reject)=>{
    const resume=()=>{signal?.removeEventListener("abort",cancel);resolve();};
    const cancel=()=>{
      const i=readQueue.indexOf(resume);
      if(i>=0)readQueue.splice(i,1);
      reject(signal?.reason);
    };
    readQueue.push(resume);
    signal?.addEventListener("abort",cancel,{once:true});
  });
  try {
    signal?.throwIfAborted();
    return await run();
  } finally {
    const next=readQueue.shift();
    if(next)next();
    else activeReads--;
  }
}

export function requestLocal(action: string, params: object, signal?: AbortSignal, workspace?: string) {
  const values = params as {op?: string; value?: unknown; patch?: Record<string,unknown>};
  const explicit = ["gloom", "services", "site", "kernels", "workflow", "terminal", "mcp", "approval", "question", "remote", "platform", "knowledge"].includes(action) || (action === "modes" && values.op==="permission" && values.value==="danger-full-access")
    || (action === "settings" && values.patch?.defaultPermission==="danger-full-access");
  const rpc=params as {service?:string;method?:string;op?:string};
  const background = action==="gloom" && (paneQueries.has(rpc.service+"."+rpc.method) ||
    (rpc.service==="events" && (rpc.method==="poll" || rpc.method==="pollBatch")));
  const interactive = ["modes","approval","question","chat","chat/cancel"].includes(action) ||
    (action==="gloom" && rpc.service==="agent" && (rpc.method==="sendConversationCommandV4"||rpc.method==="goalSession"));
  return fetch(natsumPath(endpoint + action), {
    ...(background || interactive ? {priority:background?"low" as const:"high" as const}:{}),
    method: "POST", credentials: action==="site" ? "same-origin" : natsumCredentials(), redirect: "error", cache: "no-store",
    headers: { "Content-Type": "application/json", ...workspaceHeaders(workspace), ...(explicit ? {"X-Natsum-Intent":"1"} : {}) }, body: JSON.stringify(params), signal,
  });
}

export async function* readEvents(response: Response) {
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.error?.message ?? "推理服务不可用，HTTP " + response.status);
  }
  if (!response.body) throw new Error("模型未返回响应流");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      pending += value ?? "";
      const lines = pending.split("\n");
      pending = lines.pop()!;
      for (const line of lines) if (line.trim()) yield JSON.parse(line);
      if (done) break;
    }
    if (pending.trim()) yield JSON.parse(pending);
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export function mountedPocket() {
  return typeof window!=="undefined" && window.__NATSUM_POCKET__===true &&
    /^\/natsum\/(?:devices\/[a-f0-9]{32}\/)?$/.test(window.__NATSUM_BASE_PATH__??"");
}

// 只有网站挂载的工作区握手和运行快照可以判定整台设备失权。模型、工具或文件拒绝不能退出账户。
export function checkPocketAccess(status:number, body:unknown) {
  if (!mountedPocket()) return;
  const code=(body as {error?:{code?:unknown}}|null)?.error?.code;
  // 网关与桌面会分别检查设备归属。切换账号时，桌面的拒绝可能先于网关的禁用通知到达。
  if (typeof code==="string" && (
    (status===401 && ["unauthorized","device_session_expired"].includes(code)) ||
    (status===403 && ["forbidden","account_disabled","device_owner_mismatch","remote_owner_mismatch"].includes(code)) ||
    (status===404 && code==="device_not_found") ||
    (status===409 && ["device_disabled","device_revoked"].includes(code))
  )) window.dispatchEvent(new Event("natsum:pocket-access-lost"));
}

export async function localValue<T>(action: string, params: object): Promise<T> {
  // 网站模式请求还要经过设备隧道和账号校验。为一次写入等回执，超时只读回状态。
  const rpc=params as {service?:string;method?:string;op?:string};
  // 首次安装时磁盘、系统签名检查和界面初始化可能同时发生。
  // 仅为桌面首屏查询延长回执窗口，不重试写操作或权限请求。
  const startupRead = typeof window!=="undefined" && window.__NATSUM_POCKET__!==true && "gloom" in window && (
    ((action==="settings" || action==="models") && Object.keys(params).length===0) ||
    (action==="history" && rpc.op==="list") ||
    (action==="gloom" && (paneQueries.has(rpc.service+"."+rpc.method) ||
      (rpc.service==="runtime" && rpc.method==="describe")))
  );
  const goal = action==="gloom" && rpc.service==="agent" && rpc.method==="sendConversationCommandV4" &&
    (params as {args?:{envelope?:{type?:string}}[]}).args?.[0]?.envelope?.type==="sendGoalCommand";
  const timeout = action==="knowledge" ? 120000 : goal ? 90000 : startupRead || (action==="modes" && mountedPocket()) ? 45000 : 15000;
  const invoke = async () => {
    const response = await requestLocal(action, params, AbortSignal.timeout(timeout));
    const body = await response.json();
    if (!response.ok && action==="runs" && "op" in params && params.op==="snapshot")
      checkPocketAccess(response.status,body);
    if (!response.ok || !body || !("value" in body)) throw serviceError(response.status, body?.error);
    return body.value as T;
  };
  return action==="gloom" && rpc.service && rpc.method
    ? pocketQuery(rpc.service,rpc.method,undefined,invoke) : invoke();
}
