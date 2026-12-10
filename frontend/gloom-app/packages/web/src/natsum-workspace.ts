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
