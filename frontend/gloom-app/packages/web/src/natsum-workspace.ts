// 每个页面固定自己的工作区，不能靠修改服务端全局根让另一台客户端切错目录。
export function selectedWorkspace(): string | undefined {
  // Node 测试环境没有 window：与 natsumPath 同口径降级为「无工作区头」。
  if (typeof window === "undefined") return undefined;
  const root = new URL(window.location.href).searchParams.get("workspace");
  return root?.startsWith("/") ? root : undefined;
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
export function requestLocal(action: string, params: object, signal?: AbortSignal, workspace?: string) {
  const values = params as {op?: string; value?: unknown; patch?: Record<string,unknown>};
  const explicit = ["gloom", "services", "site", "kernels", "workflow", "terminal", "mcp", "approval", "question", "remote", "platform"].includes(action) || (action === "modes" && values.op==="permission" && values.value==="danger-full-access")
    || (action === "settings" && values.patch?.defaultPermission==="danger-full-access");
  return fetch(natsumPath(endpoint + action), {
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

// 只有网站挂载的工作区握手和运行快照可以判定整台设备失权。模型、工具或文件拒绝不能退出账户。
export function checkPocketAccess(status:number, body:unknown) {
  if (typeof window==="undefined" || !window.__NATSUM_POCKET__ ||
      !/^\/natsum\/(?:devices\/[a-f0-9]{32}\/)?$/.test(window.__NATSUM_BASE_PATH__??"")) return;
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
  const response = await requestLocal(action, params, AbortSignal.timeout(15000));
  const body = await response.json();
  if (!response.ok && action==="runs" && "op" in params && params.op==="snapshot")
    checkPocketAccess(response.status,body);
  if (!response.ok || !body || !("value" in body)) throw serviceError(response.status, body?.error);
  return body.value;
}
