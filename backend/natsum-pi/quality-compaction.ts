// Reused native compaction integration; fixed source recorded in docs/compaction-source-lock.json.
/** Dedicated on-demand local summaries; preserve Pi's native checkpoint transaction. */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { execFile } from "node:child_process";
import { readFileSync } from "node:fs";
import { promisify } from "node:util";

const SERVICE_CONFIG_PATH = process.env.NATSUM_COMPACTION_SERVICE_CONFIG;

function loadCompactorService() {
  try {
    if (process.env.NATSUM_AUX_MODEL) return {
      provider: "natsum_auxiliary", id: process.env.NATSUM_AUX_MODEL,
      name: "Natsum 9B context summary", port: 0, baseUrl: process.env.NATSUM_OPENAI_BASE_URL,
      contextWindow: Number(process.env.NATSUM_AUX_CONTEXT_TOKENS || 2097152),
      maxTokens: Number(process.env.NATSUM_AUX_MAX_TOKENS || 32768),
    };
    if (!SERVICE_CONFIG_PATH) throw new Error("Missing explicit compaction configuration");
    const raw = JSON.parse(readFileSync(SERVICE_CONFIG_PATH, "utf8"));
    return {
      provider: String(raw.provider || "local-compactor"),
      id: String(raw.model_id),
      port: Number(raw.port || 8014),
      name: String(raw.display_name || raw.model_id),
      contextWindow: Number(raw.pipeline_context_tokens || 2097152),
      maxTokens: Number(raw.max_output_tokens || 16384),
    };
  } catch {
    throw new Error("Natsum auxiliary compaction configuration is unavailable");
  }
}

const SERVICE = loadCompactorService();

export const QUALITY_COMPACTION = Object.freeze({ thinkingTokens: 2048, outputTokens: SERVICE.maxTokens });
export const COMPACTOR = Object.freeze({
  provider: SERVICE.provider, id: SERVICE.id,
  baseUrl: "baseUrl" in SERVICE ? SERVICE.baseUrl : `http://127.0.0.1:${SERVICE.port}/v1`, api: "openai-completions",
  name: SERVICE.name, reasoning: false,
  input: ["text"], contextWindow: SERVICE.contextWindow, maxTokens: SERVICE.maxTokens,
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
  compat: { supportsStore: false, supportsDeveloperRole: false, supportsReasoningEffort: false },
});

export async function ensureCompactor(signal?: AbortSignal) {
  const python = process.env.NATSUM_COMPACTOR_PYTHON, control = process.env.NATSUM_COMPACTOR_CONTROL;
  if (!python || !control) throw new Error("Auxiliary startup belongs to the Natsum host; supply an ensure callback");
  await promisify(execFile)(
    python,
    ["-B", control, "--ensure"],
    { timeout: 20000, signal, maxBuffer: 65536 },
  );
}

type LocalModel = { id: string; provider: string; baseUrl?: string };

function isQwen4(model?: LocalModel): boolean {
  if (model?.provider !== "local-inventory-omlx" || ![
    "Qwen4-35B-A3B-SC117-UD-Q4_K_XL", "Qwen4-35B-A3B-SC117-UD-Q8_K_XL",
    "Qwen4-35B-A3B-OpenUncensored-Q8_0",
  ].includes(model.id) || !model.baseUrl) return false;
  try {
    const url = new URL(model.baseUrl);
    return url.protocol === "http:" && ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname);
  } catch { return false; }
}

/** Only the request adapter sees the physical window; the session still sees 256K. */
export function requestWindowModel<T extends LocalModel>(model: T): T {
  return isQwen4(model) ? { ...model, contextWindow: 1048576 } : model;
}

export function isLocalConversation(model?: LocalModel): boolean {
  const qwen4 = isQwen4(model);
  if (!model?.baseUrl || (!qwen4 && !["local-omlx", "local-ds4", "local-qwen-q8", "grant-ai", "local-27b-gguf", "local-qwen-27b", "local-inventory-llama"].includes(model.provider))) return false;
  try {
    const url = new URL(model.baseUrl);
    return url.protocol === "http:" && ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname);
  } catch { return false; }
}

export function budgetField(model?: LocalModel): string | undefined {
  if (!model?.baseUrl) return;
  let url: URL;
  try { url = new URL(model.baseUrl); } catch { return; }
  if (url.protocol !== "http:" || !["127.0.0.1", "localhost", "[::1]"].includes(url.hostname)) return;
  if (model.provider === "local-omlx" && [
    "Huihui-Qwen3.8-27B-8bit", "GLM-5.3-Flash-Abliterated-Q4",
  ].includes(model.id)) return "thinking_budget";
  if (model.provider === "local-qwen-q8" && ["Huihui-Qwen3.8-Flash-Next-Q8_0", "Qwen3.8-Flash-Next-UD-Q4_K_XL"].includes(model.id)) {
    return url.port === "8000" ? "thinking_budget" : url.port === "8007" ? "reasoning_budget_tokens" : undefined;
  }
  if (model.provider === "local-27b-gguf" && model.id === "local/Qwen3.8-27B-Heretic-Q4-MTP" && url.port === "8000") {
    return "thinking_budget";
  }
  if (model.provider === "local-qwen-27b" && model.id === "Qwen3.8-27B-TurboFCFusion-735-882-Here-Uncen-NEO-CODER-MAX-MTP-Q4_K_M") {
    return url.port === "8000" ? "thinking_budget" : url.port === "8007" ? "reasoning_budget_tokens" : undefined;
  }
  // V4 moved from DwarfStar (8005) to the native Llama router (8007).
  // Its thinking budget is request-scoped too; never send it to the old backend.
  if (model.provider === "local-ds4" && model.id === "deepseek-reasoner" && url.port === "8007") {
    return "reasoning_budget_tokens";
  }
}

export function withCompactionBudget(payload: unknown, model: LocalModel): unknown | undefined {
  const field = budgetField(model);
  if (!field || !payload || typeof payload !== "object" || Array.isArray(payload)) return;
  const source = payload as Record<string, unknown>;
  if (source.model !== model.id) return;
  return {
    ...source,
    ["max_completion_tokens" in source ? "max_completion_tokens" : "max_tokens"]: QUALITY_COMPACTION.outputTokens,
    [field]: QUALITY_COMPACTION.thinkingTokens,
    chat_template_kwargs: {
      ...(source.chat_template_kwargs && typeof source.chat_template_kwargs === "object"
        ? source.chat_template_kwargs : {}),
      enable_thinking: true,
    },
  };
}

/** Dependency injection permits offline tests without loading real user settings. */
export function registerQualityCompaction(pi: ExtensionAPI, nativeCompact: (...args: any[]) => Promise<any>,
  options: { ensure?: (signal?: AbortSignal) => Promise<unknown>; auxiliary?: any; isConversation?: (model: any) => boolean; apiKey?: string } = {}) {
  const auxiliary = options.auxiliary ?? COMPACTOR;
  pi.registerProvider(auxiliary.provider, {
    name: "本机专用上下文压缩", baseUrl: auxiliary.baseUrl,
    apiKey: options.apiKey ?? "local-compaction-only", api: "openai-completions",
    models: [{ ...auxiliary }],
  });
  pi.on("session_before_compact", async (event, ctx) => {
    const model = ctx.model;
    if (!model || !(options.isConversation ?? isLocalConversation)(model)) return;
    if (event.signal.aborted) return { cancel: true };
    if (ctx.hasUI) ctx.ui.notify("专用 Qwen 压缩：按需加载，结束后释放；聊天模型保持驻留。", "info");

    // Pi's compaction uses the raw stream function and skips ordinary provider
    // hooks. Reuse its native cut points, split-turn handling and checkpoint
    // validation, supplying only a request-scoped stream adapter.
    const summaryModel = { ...auxiliary };
    const summaryStream = (requestModel: any, context: any, options: any) =>
      ctx.modelRegistry.streamSimple(requestModel, context, {
        ...options,
        maxTokens: auxiliary.maxTokens,
        apiKey: options.apiKey ?? "local-compaction-only",
        onPayload: async (payload: unknown, physicalModel: LocalModel) => {
          const prior = options?.onPayload ? await options.onPayload(payload, physicalModel) : undefined;
          const source: any = prior === undefined ? payload : prior;
          if (!source || typeof source !== "object") return;
          const { thinking_budget, reasoning_budget_tokens, reasoning_effort, ...rest } = source;
          return { ...rest, model: auxiliary.id, max_tokens: auxiliary.maxTokens,
            chat_template_kwargs: { ...rest.chat_template_kwargs, enable_thinking: false } };
        },
      });
    try {
      await (options.ensure ?? ensureCompactor)(event.signal);
      event.signal.throwIfAborted();
      // Preserve the native file ledger across extension-generated checkpoints.
      const previous: any = [...event.branchEntries].reverse().find((entry: any) => entry.type === "compaction");
      for (const name of ["readFiles", "modifiedFiles"]) {
        const values = previous?.details?.[name];
        const set = name === "readFiles" ? event.preparation.fileOps.read : event.preparation.fileOps.edited;
        if (Array.isArray(values)) for (const value of values) if (typeof value === "string") set.add(value);
      }
      const result = await nativeCompact(
        event.preparation, summaryModel, undefined, undefined,
        event.customInstructions, event.signal, "off", summaryStream,
      );
      if (event.signal.aborted) return { cancel: true };
      if (!result?.summary?.trim()) throw new Error("Empty compaction summary");
      return { compaction: result };
    } catch (error) {
      // Returning undefined would silently run the old 8K compaction again.
      // A cancellation appends no checkpoint and preserves the original branch.
      if (ctx.hasUI) {
        const capped = error instanceof Error && /token cap|incomplete/.test(error.message);
        ctx.ui.notify(event.signal.aborted ? "压缩已取消，原始对话保留。" : capped
          ? "摘要达到输出上限，未保存不完整摘要；原始对话保留。"
          : `专用 Qwen 压缩未完成${error instanceof Error ? `：${error.message.slice(0, 260)}` : ""}。原始对话保留；未切回大模型重复压缩。`, "warning");
      }
      return { cancel: true };
    }
  });
}

export default async function qualityCompaction(pi: ExtensionAPI) {
  const { compact } = await import("@earendil-works/pi-coding-agent");
  // Pi uses contextWindow both for compaction and the request's answer-room
  // clamp. Keep 256K for the former and use the real 1M backend for the latter.
  // No model list/base URL is supplied, preserving the existing provider layer.
  const { streamSimpleOpenAICompletions } = await import("@earendil-works/pi-ai");
  pi.registerProvider("local-inventory-omlx", {
    api: "openai-completions",
    streamSimple: (model, context, options) => streamSimpleOpenAICompletions(requestWindowModel(model), context, options),
  });
  registerQualityCompaction(pi, compact);
  pi.registerCommand("compact-quality", {
    description: "查看专用 Qwen 按需压缩策略；普通对话 High 不变",
    handler: async (_args, ctx) => {
      const active = loadCompactorService();
      ctx.ui.notify(isLocalConversation(ctx.model)
        ? `本地模型使用专用压缩模型 ${active.name}（${active.id}）：按需加载、直接摘要、结束释放。${Math.round(active.maxTokens / 1024)}K 输出上限；分段服务容量不代表原生窗口扩展。普通对话 High 不变。`
        : "当前为其他提供商，继续使用 Pi 原生压缩；本地专用压缩未被触发。", "info");
    },
  });
}
