import { z } from "zod";
import {
  parseGloomBuiltinModelConfigRules,
  parseGloomBuiltinProviderConfigRules,
  type ModelConfigRules,
  type ProviderConfigMap,
  type ProviderTemplateMap,
} from "@gloom/provider";

export const GLOOM_BUILTIN_RELEASE_SCHEMA_VERSION = 1 as const;
const RETIRED_ZAPI_PROVIDER_ID = "builtin:zapi";

export interface GloomBuiltinConfigContent {
  readonly providers: ProviderConfigMap;
  readonly providerTemplates: ProviderTemplateMap;
  readonly modelConfigRules: ModelConfigRules;
}

export interface GloomBuiltinRelease {
  readonly schemaVersion: typeof GLOOM_BUILTIN_RELEASE_SCHEMA_VERSION;
  readonly revision: number;
  readonly config: GloomBuiltinConfigContent;
}

const releaseSchema = z
  .object({
    schemaVersion: z.literal(GLOOM_BUILTIN_RELEASE_SCHEMA_VERSION),
    revision: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER),
    config: z
      .object({
        providerConfigRules: z.unknown(),
        modelConfigRules: z.unknown(),
      })
      .strict(),
  })
  .strict();

export function decodeGloomBuiltinRelease(input: unknown): GloomBuiltinRelease {
  const parsed = releaseSchema.parse(input);
  const { providers, providerTemplates } = parseGloomBuiltinProviderConfigRules(
    parsed.config.providerConfigRules,
  );
  // ZAPI 已退出产品，旧 Remote Release 或 LKG 不能在 Renderer 静态入口删除后
  // 又通过目标 Host Registry 将它重新发布。拒绝整份不兼容 Release，让 Source 回落到兼容候选。
  if (providers.has(RETIRED_ZAPI_PROVIDER_ID)) {
    throw new Error(`Gloom Built-in Release 包含已退出的 Provider: ${RETIRED_ZAPI_PROVIDER_ID}`);
  }
  return Object.freeze({
    schemaVersion: GLOOM_BUILTIN_RELEASE_SCHEMA_VERSION,
    revision: parsed.revision,
    config: Object.freeze({
      providers,
      providerTemplates,
      modelConfigRules: parseGloomBuiltinModelConfigRules(parsed.config.modelConfigRules),
    }),
  });
}

export function encodeGloomBuiltinRelease(release: GloomBuiltinRelease): object {
  return {
    schemaVersion: GLOOM_BUILTIN_RELEASE_SCHEMA_VERSION,
    revision: release.revision,
    config: {
      providerConfigRules: {
        templateRules: release.config.providerTemplates.toJSON(),
        providerRules: release.config.providers.toJSON(),
      },
      modelConfigRules: release.config.modelConfigRules.toGloomBuiltinJSON(),
    },
  };
}

export function serializeGloomBuiltinRelease(release: GloomBuiltinRelease): string {
  return JSON.stringify(encodeGloomBuiltinRelease(release));
}
