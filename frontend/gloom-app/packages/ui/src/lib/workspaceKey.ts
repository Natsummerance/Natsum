/**
 * 身份/隔离语义统一使用 workspaceIdentity，旧本地调用没有 identity 时回退路径。
 * 不包含 remoteSessionId：它描述连接实例，不改变 workspace 身份。
 */
export function getWorkspaceKey(workspacePath: string, workspaceIdentity?: string | null): string {
  return workspaceIdentity?.trim() || workspacePath;
}

// 网站按账号和安装实例分配挂载。localStorage 只按来源分区，单靠目录、项目或会话 ID
// 会让同一浏览器的另一台电脑读到旧输入。只隔离持久化键，不改变 Host 的工作区身份。
type PocketWindow = Window & { __NATSUM_POCKET__?: boolean; __NATSUM_BASE_PATH__?: string };
const page = typeof window === "undefined" ? undefined : (window as PocketWindow);
const mount = page?.__NATSUM_POCKET__ ? page.__NATSUM_BASE_PATH__ : undefined;
const storagePrefix = mount && /^\/natsum\/(?:devices\/[a-f0-9]{32}\/)?$/.test(mount) ? mount : "";

export function workspaceStorageKey(key: string): string {
  return storagePrefix + key;
}
