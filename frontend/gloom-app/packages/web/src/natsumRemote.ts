// 远程跳转统一出口：所有远程功能都经 Deeksuck 网站打开。
// 站点地址跟随运行时站点配置（后端 /v1/workspace/info 的 deeksuckOrigin），
// 后端不可用时退回同主机 8800 端口。
import { natsumPath } from "./natsum-chat.js";
import { workspaceHeaders } from "./natsum-workspace.js";

const FALLBACK_PORT = 8800;
let cachedOrigin: string | undefined;
let pending: Promise<string> | undefined;

function fallbackOrigin(): string {
  try {
    const url = new URL(window.location.origin);
    url.port = String(FALLBACK_PORT);
    return url.origin;
  } catch {
    return `http://127.0.0.1:${FALLBACK_PORT}`;
  }
}

export function deeksuckOrigin(): Promise<string> {
  if (cachedOrigin) return Promise.resolve(cachedOrigin);
  if (!pending) {
    pending = (async () => {
      let origin: string | undefined;
      try {
        const response = await fetch(natsumPath("/natsum-files/v1/workspace/info"), {
          method: "POST", credentials: "same-origin", redirect: "error", cache: "no-store",
          headers: { "Content-Type": "application/json", ...workspaceHeaders() }, body: "{}",
        });
        const body = await response.json();
        const value = body && typeof body === "object" ? (body as { value?: { deeksuckOrigin?: unknown } }).value : undefined;
        if (response.ok && typeof value?.deeksuckOrigin === "string" && value.deeksuckOrigin) origin = value.deeksuckOrigin;
      } catch { /* 后端不可达时退回本机站点端口 */ }
      cachedOrigin = origin ?? fallbackOrigin();
      return cachedOrigin;
    })();
  }
  return pending;
}

// 需要改导向 Deeksuck 站点的远程主机；其它来源（站点本身或用户自选外链）原样保留。
const REMOTE_HOSTS = new Set([
  "gloom.ai",
  "www.gloom.ai",
  "applink.feishu.cn",
  "gloom-ai.feishu.cn",
  "discord.gg",
  "www.discord.gg",
]);

export async function remoteUrlFor(original: string): Promise<string> {
  let parsed: URL;
  try {
    parsed = new URL(original);
  } catch {
    return original;
  }
  if ((parsed.protocol !== "https:" && parsed.protocol !== "http:") || !REMOTE_HOSTS.has(parsed.host)) return original;
  const site = new URL(await deeksuckOrigin());
  // 产品文档入口指向站点 Natsum 设备与下载页；其余远程入口落到站点首页。
  if (parsed.pathname.startsWith("/docs")) return site.origin + "/natsum/";
  return site.origin + "/";
}