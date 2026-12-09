// 远端 Gloom Agent 以「独立 node + 编译产物 gloom.cjs」的形态运行，而不是各平台内嵌 node 的原生二进制。
// 远端部署时本来就有一份独立 node（用于跑 gloom-server.cjs），agent 复用它执行 gloom.cjs 即可。
//
// 部署布局：把 gloom.cjs 放到 agents/<provider>/gloom.cjs，再写一个同名 wrapper —— 就是 resolver
// 期望找到的可执行入口（如 agents/gloom/gloom-agent）—— 由它用远端 node 执行 gloom.cjs。
// 这样 provider runtime resolver 不需要区分原生/JS，照旧找 gloom-agent 这个可执行文件即可。
// 开发态与生产态共用同一份 wrapper 语义。

export const REMOTE_AGENT_BUNDLE_NAME = "gloom.cjs";

export function buildRemoteAgentBundleWrapper(runtimeResourceDir: string): string {
  return [
    "#!/bin/sh",
    "set -eu",
    'runtime_root="${GLOOM_SERVER_RUNTIME_ROOT:-$HOME/.gloom/server}"',
    `exec "$runtime_root/node" "$HOME/.gloom/server/agents/${runtimeResourceDir}/${REMOTE_AGENT_BUNDLE_NAME}" "$@"`,
    "",
  ].join("\n");
}

export function isRemoteAgentBundleWrapperCurrent(
  content: string,
  runtimeResourceDir: string,
): boolean {
  return content.replace(/\r\n/g, "\n") === buildRemoteAgentBundleWrapper(runtimeResourceDir);
}
