export type GloomAgentBinaryKind = "native-binary";

export interface GloomAgentRuntimeDescriptor {
  binaryKind: GloomAgentBinaryKind;
  binaryEnvVar: string;
  bundledResourceDir: string;
  version: string;
  spawnArgs: string[];
  nativeConfigDir: string;
  nativeConfigFileName: string;
  missingBinaryMessage: string;
  resolveEntrySegments(platform: string): string[];
  /**
   * 桌面端把 agent 的 JS bundle（gloom.cjs）打进 resources/gloom，由 app 内置的 Electron Node runtime
   * （ELECTRON_RUN_AS_NODE）直接执行，避免再随包内置一份独立 Node 二进制。
   * 这里只放纯 JS 入口文件名，平台无关（与 resolveEntrySegments 的原生二进制路径平行）。
   */
  nodeBundleEntryFile: string;
  resolveNodeBundleSegments(): string[];
}

export function resolvePlatformBinaryName(binaryName: string, platform: string): string {
  return platform === "win32" ? `${binaryName}.exe` : binaryName;
}

export const GLOOM_AGENT_RUNTIME: GloomAgentRuntimeDescriptor = {
  binaryKind: "native-binary",
  binaryEnvVar: "GLOOM_BINARY_PATH",
  bundledResourceDir: "gloom",
  version: "0.13.3",
  spawnArgs: ["app-server", "--stdio"],
  nativeConfigDir: ".gloom/cli",
  nativeConfigFileName: "config.json",
  missingBinaryMessage:
    "[Gloom Agent] gloom binary 未找到，请设置 GLOOM_AGENT_WORKDIR、GLOOM_BINARY_PATH 或先准备 Gloom 运行时资源",
  resolveEntrySegments: (platform) => [resolvePlatformBinaryName("gloom-agent", platform)],
  nodeBundleEntryFile: "gloom.cjs",
  resolveNodeBundleSegments() {
    return [this.nodeBundleEntryFile];
  },
};

export function getGloomAgentRuntime(): GloomAgentRuntimeDescriptor {
  return GLOOM_AGENT_RUNTIME;
}
