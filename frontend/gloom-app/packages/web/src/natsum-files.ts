import { createNatsumClient, createGloomFileAdapter } from "@natsum/frontend-protocol";
import {natsumPath} from "./natsum-chat.js";
import {checkPocketAccess,isWorkspaceRoot,mountedPocket,workspaceHeaders} from "./natsum-workspace.js";

export interface WorkspaceEntry { name: string; path: string; type: "file" | "directory"; isSymbolicLink?: boolean }
export interface TextSlice { path: string; content: string; offset: number; bytesRead: number; totalBytes: number; truncated: boolean; isBinary: boolean }
export interface WorkspaceFileService {
  readdir(params: {path: string; includeHidden?: boolean}): Promise<WorkspaceEntry[]>;
  readTextFile(params: {path: string; offset?: number; length?: number}): Promise<TextSlice>;
}
const paths: Record<string, string> = {
  "workspace.info": "/v1/workspace/info", "workspace.files.list": "/v1/files/readdir", "workspace.files.readText": "/v1/files/read-text",
};
export class WorkspaceTransportError extends Error {}
function disconnected(): never {
  // 目录读取失败或模型刷新超时只影响当前请求。保留编辑器和运行订阅，
  // 由首次握手负责重连，Pocket 的撤权另由 checkPocketAccess 处理。
  throw new WorkspaceTransportError("工作区连接暂时中断");
}
const client = createNatsumClient({
  async call(operation, request, options) {
    const path = paths[operation];
    if (!path) throw new Error(`Natsum 不支持此文件操作：${operation}`);
    let response: Response;
    try {
      response = await fetch(natsumPath(`/natsum-files${path}`), {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", ...workspaceHeaders() }, body: JSON.stringify(request), signal: options.signal,
      });
    } catch (error) {
      if (options.signal?.aborted) throw error;
      return disconnected();
    }
    if (response.status >= 500 || (mountedPocket() && response.status===408)) return disconnected();
    let body: unknown;
    try { body = await response.json(); } catch (error) {
      if(options.signal?.aborted)throw error;
      return disconnected();
    }
    if (!response.ok) {
      if (operation==="workspace.info") checkPocketAccess(response.status,body);
      if (mountedPocket() && response.status===409 &&
          (body as {error?:{code?:unknown}}|null)?.error?.code==="device_reconnected") return disconnected();
      const message = typeof body === "object" && body !== null && "error" in body
        && typeof body.error === "object" && body.error !== null && "message" in body.error
        && typeof body.error.message === "string" ? body.error.message : `HTTP ${response.status}`;
      throw new Error(message);
    }
    if (typeof body !== "object" || body === null || !("value" in body)) throw new Error("文件服务响应格式无效");
    return body.value;
  },
});
const identity = (value: unknown) => value;
const fileAdapter = createGloomFileAdapter(client, {
  readdir: { operation: "workspace.files.list", request: identity, response: identity },
  readTextFile: { operation: "workspace.files.readText", request: identity, response: identity },
});
export const fileService: WorkspaceFileService = {
  readdir: (params) => fileAdapter.readdir!(params),
  readTextFile: (params) => fileAdapter.readTextFile!(params),
};
export interface WorkspaceInfo {
  agentTools?: {modes:string[]; mcp:boolean; maxSteps:number; maxTotalSteps:number; maxDepth:number; maxChildren:number} | null;
  root: string; defaultRoot?:string; runsEnabled?:boolean; terminalEnabled?: boolean; executors?: {id: string; name: string; ready: boolean; installable?:boolean; capabilities?:Record<string,unknown>}[]; omlxEnabled?: boolean; deeksuckEnabled?: boolean; deeksuckOrigin?: string | null; historyEnabled?: boolean; modesEnabled?: boolean }
export async function getWorkspaceInfo(signal?: AbortSignal, workspace?: string): Promise<WorkspaceInfo> {
  const info = workspace ? await fetch(natsumPath("/natsum-files/v1/workspace/info"), {
    method:"POST", credentials:"same-origin", redirect:"error", cache:"no-store", headers:{"Content-Type":"application/json", ...workspaceHeaders(workspace)}, body:"{}", signal,
  }).then(async response => {
    const body = await response.json();
    if (!response.ok) checkPocketAccess(response.status,body);
    if (!response.ok || !("value" in body)) throw new Error(body?.error?.message ?? "无法打开项目工作区");
    return body.value;
  }) : await client.call("workspace.info", {}, {signal});
  if (typeof info !== "object" || info === null || !("root" in info) || !isWorkspaceRoot(info.root)) {
    throw new Error("文件服务未返回有效的授权工作区");
  }
  return info as WorkspaceInfo;
}
