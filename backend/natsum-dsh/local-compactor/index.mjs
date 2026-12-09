// Reused native compaction integration; fixed source recorded in docs/compaction-source-lock.json.
/** Scoped lifecycle/image projection around DSH's public native summary hook. */
import { execFile } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { promisify } from 'node:util';
import {record,attachDiagnostics} from './diagnostics.mjs';

export const inject = ['compaction'];
const SERVICE_CONFIG = process.env.NATSUM_COMPACTION_SERVICE_CONFIG;
const CONTROL = process.env.NATSUM_COMPACTOR_CONTROL;
const PYTHON = process.env.NATSUM_COMPACTOR_PYTHON;
const qwen4Models = new Set(['Qwen4-35B-A3B-SC117-UD-Q4_K_XL', 'Qwen4-35B-A3B-SC117-UD-Q8_K_XL', 'Qwen4-35B-A3B-OpenUncensored-Q8_0']);

function loadServiceConfig() {
  try {
    if(process.env.NATSUM_AUX_MODEL)return {provider:'natsum_auxiliary',modelId:process.env.NATSUM_AUX_MODEL,maxTokens:Number(process.env.NATSUM_AUX_MAX_TOKENS||32768)};
    if(!SERVICE_CONFIG)throw Error('Missing explicit compaction configuration');
    const raw = JSON.parse(readFileSync(SERVICE_CONFIG, 'utf8'));
    return {
      provider: String(raw.provider || 'local-compactor'),
      modelId: String(raw.model_id || ''),
      maxTokens: Number(raw.max_output_tokens || 16384),
    };
  } catch {
    throw Error('Natsum auxiliary compaction configuration is unavailable');
  }
}

export function projectImages(value) {
  if (Array.isArray(value)) return value.map(projectImages);
  if (!value || typeof value !== 'object') return value;
  if (value.type === 'image') {
    const ref = [value.attachmentId, value.id, value.source?.id, value.source?.path]
      .filter(x => typeof x === 'string' && x.length < 300 && !x.startsWith('data:')).join(' ');
    return { type: 'text', text: `[图像证据保留在原始会话${ref ? `：${ref}` : ''}；本次文字摘要不重新解读图像]` };
  }
  return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, projectImages(item)]));
}

export async function ensureService(signal) {
  if(!PYTHON||!CONTROL)throw Error('Auxiliary startup belongs to the Natsum host; supply an ensure callback');
  await promisify(execFile)(PYTHON, ['-B', CONTROL, '--ensure'], { signal, timeout: 20000, maxBuffer: 65536 });
}

export function attach(engine, ensure = ensureService, summaryProvider) {
  summaryProvider ??= loadServiceConfig().provider;
  const original = engine.summarize;
  if (typeof original !== 'function') throw new Error('DSH 原生 summarize 接口不匹配，未替换压缩实现。');
  async function summarize(input, agent, signal) {
    const latest = agent.session.requestHeader()?.config;
    const target = latest?.provider && latest?.model ? latest : agent.options;
    const override = this.config.modelPolicies?.find(p => p.provider === target?.provider && p.model === target?.model);
    const provider = override?.summarizationProvider ?? this.config.summarizationProvider;
    if (provider !== summaryProvider) return original.call(this, input, agent, signal);
    signal?.throwIfAborted();
    await ensure(signal);
    signal?.throwIfAborted();
    // Original session and attachments are immutable. Only this auxiliary text request is projected.
    const result = await original.call(this, { ...input, messages: projectImages(input.messages) }, agent, signal);
    record('summary_returned', this, agent);
    return result;
  }
  engine.summarize = summarize;
  return () => { if (engine.summarize === summarize) engine.summarize = original; };
}

export function apply(ctx) {
  const service = loadServiceConfig();
  const config = ctx.compaction.config;
  const policies = config.modelPolicies;
  const template = policies?.find(policy => policy.summarizationProvider === service.provider);
  if (template) {
    try {
      const syncedTemplate = service.modelId
        ? {...template, summarizationModel: service.modelId, maxTokens: service.maxTokens}
        : template;
      const catalog = JSON.parse(readFileSync(join(homedir(), 'AI/state/client-model-catalog/catalog.json'), 'utf8'));
      const extra = catalog.version === 1 ? catalog.entries
        .filter(entry => [8000, 8007].includes(entry.port) &&
          !policies.some(policy => policy.provider === entry.provider && policy.model === entry.id))
        .map(entry => ({...syncedTemplate, provider: entry.provider, model: entry.id})) : [];
      const budgets = new Map((catalog.entries ?? []).filter(item =>
        Number.isSafeInteger(item.compactionTriggerTokens) && item.compactionTriggerTokens > 0 &&
        item.compactionTriggerTokens < item.contextWindow && item.backendContextWindow >= item.contextWindow)
        .map(item => [item.provider + '/' + item.id, qwen4Models.has(item.id) && ['local-omlx', 'local-inventory-omlx'].includes(item.provider) && item.piContextWindow && item.piCompactionTriggerTokens
          ? {...item, contextWindow: item.piContextWindow, compactionTriggerTokens: item.piCompactionTriggerTokens} : item]));
      const needsModelSync = Boolean(service.modelId && policies.some(p =>
        p.summarizationProvider === service.provider && p.summarizationModel !== service.modelId));
      if (extra.length || budgets.size || needsModelSync) {
        ctx.compaction.config = {...config, modelPolicies: [...policies, ...extra].map(policy => {
          const updated = (service.modelId && policy.summarizationProvider === service.provider)
            ? {...policy, summarizationModel: service.modelId, maxTokens: service.maxTokens}
            : policy;
          const budget = budgets.get(updated.provider + '/' + updated.model);
          return budget ? {...updated, thresholdRatio: budget.compactionTriggerTokens / budget.contextWindow,
            headroomTokens: budget.contextWindow - budget.compactionTriggerTokens,
            ...(qwen4Models.has(updated.model) && ['local-omlx', 'local-inventory-omlx'].includes(updated.provider) ? {maxTokens: 65536, retainTokens: 32768} : {})} : updated;
        })};
      }
      if (budgets.size && typeof ctx.compaction.compactPressure === 'function') {
        const engine = ctx.compaction;
        const native = engine.compactPressure;
        // Only the pressure meter charges completion tokens against the logical window.
        // The generation request retains its original limit inside the larger native slot.
        engine.compactPressure = function pressure(agent, header, signal, requireBelowThreshold) {
          const target = header.config;
          const budget = budgets.get(target.provider + '/' + target.model);
          if (budget) {
            const extraRoom = budget.backendContextWindow - budget.contextWindow;
            header = {...header, config: {...target, maxTokens: Math.max(0, (target.maxTokens ?? budget.maxTokens) - extraRoom)}};
          }
          return native.call(this, agent, header, signal, requireBelowThreshold);
        };
        const wrapped = engine.compactPressure;
        ctx.on('dispose', () => { if (engine.compactPressure === wrapped) engine.compactPressure = native; });
      }
    } catch (error) {
      if (!['ENOENT', 'ENOTDIR'].includes(error.code) && !(error instanceof SyntaxError)) throw error;
    }
  }
  ctx.on('dispose', attach(ctx.compaction));
  ctx.on('dispose', attachDiagnostics(ctx.compaction));
}
