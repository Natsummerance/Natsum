export const GLOOM_BUILTIN_PROVIDER_CONFIG_FILE_ENV = "GLOOM_BUILTIN_PROVIDER_CONFIG_FILE";
export const GLOOM_BUILTIN_PROVIDER_BUNDLED_CONFIG_FILE_ENV =
  "GLOOM_BUILTIN_PROVIDER_BUNDLED_CONFIG_FILE";
export const GLOOM_PERSONAL_PROVIDER_CONFIG_FILE_ENV = "GLOOM_PERSONAL_PROVIDER_CONFIG_FILE";
export const PERSONAL_PROVIDER_CONFIG_FILE_NAME = "provider_config.json";

export interface NodeProviderRuntimePaths {
  readonly gloomBuiltinFilePath: string;
  readonly personalFilePath: string;
}

export function createNodeProviderRuntimePathEnv(
  paths: NodeProviderRuntimePaths,
): Record<string, string> {
  return {
    [GLOOM_BUILTIN_PROVIDER_CONFIG_FILE_ENV]: paths.gloomBuiltinFilePath,
    [GLOOM_PERSONAL_PROVIDER_CONFIG_FILE_ENV]: paths.personalFilePath,
  };
}

export function resolveNodeProviderRuntimePaths(
  env: Readonly<Record<string, string | undefined>>,
): NodeProviderRuntimePaths | null {
  const gloomBuiltinFilePath = env[GLOOM_BUILTIN_PROVIDER_CONFIG_FILE_ENV]?.trim();
  const personalFilePath = env[GLOOM_PERSONAL_PROVIDER_CONFIG_FILE_ENV]?.trim();
  if (!gloomBuiltinFilePath && !personalFilePath) return null;
  if (!gloomBuiltinFilePath || !personalFilePath) {
    throw new Error("Gloom Built-in 与 Personal Provider Config 路径必须同时提供");
  }
  return Object.freeze({ gloomBuiltinFilePath, personalFilePath });
}
