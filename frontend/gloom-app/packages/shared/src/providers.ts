import { z } from "zod";

/**
 * Gloom agent 提供方的单一真源。
 *
 * 类型 GloomProvider、运行时 schema gloomProviderSchema 都从这里派生,
 * 避免各处内联 z.enum([...]) 副本随新增/删除 provider 漂移。
 * 本模块只依赖 zod(叶子),可被 validation / gloom-protocol 等无环引用。
 */
export const GLOOM_PROVIDERS = ["gloom"] as const;

export const gloomProviderSchema = z.enum(GLOOM_PROVIDERS);

export type GloomProvider = (typeof GLOOM_PROVIDERS)[number];
