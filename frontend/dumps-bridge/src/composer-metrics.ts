// Natsum → Dumps sessionStats, tokenUsage and contextPressure projections.
// Keep their counters disjoint. Per-request measurements and the owner's
// aggregate describe the same tokens. Never add the two together.
type ModelCall = {
  callId: string
  startedAt: number
  endedAt?: number
  firstTokenAt?: number
  durationMs: number
  usage?: Record<string, unknown>
}
export interface TurnReading {
  id: string
  model: string
  provider?: string
  started: number
  firstToken?: number
  ended?: number
  state: string
  usage?: Record<string, unknown>
  modelCalls?: readonly ModelCall[]
  compaction?: { origin: string; status: string; tokensAfter?: number }
  text?: string
  answer?: string
  reasoning?: string
  tools?: readonly { name?: string; input?: unknown; result?: unknown; summary?: string; inputText?: string; started?: number; ended?: number }[]
}
interface Snapshot { sessionId: string; turns: readonly TurnReading[] }
export interface StatsChat {
  subscribe(listener: () => void): () => void
  getSnapshot(): Snapshot
}
export type ModelCatalog = readonly { id: string; provider?: string; contextWindow?: number }[]

const number = (value: unknown): number | undefined =>
  typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : undefined
function count(value: unknown): number | undefined {
  const n = number(value)
  return n !== undefined && Number.isSafeInteger(n) ? n : undefined
}

function modelCalls(turn: TurnReading) {
  return [...new Map((turn.modelCalls ?? []).map(call => [call.callId,call])).values()]
    .sort((a,b) => a.startedAt - b.startedAt)
}

function counters(turn: TurnReading, calls: ModelCall[]) {
  const u = {...turn.usage}
  for (const key of ['prompt_tokens','completion_tokens','cached_tokens','cache_creation_input_tokens']) {
    if (u[key] !== undefined) continue
    const measured = calls.map(call => count(call.usage?.[key])).filter(value => value !== undefined)
    if (measured.length) u[key] = measured.reduce((sum,n) => sum + n,0)
  }
  return u
}

/** Weighted throughput follows Dumps' deriveStats: only token/time pairs contribute. */
export function projectPerformance(turns: readonly TurnReading[]) {
  const sessionStats = {turns: 0, steps: 0, llmMs: 0, toolMs: 0, ttftMs: 0, ttftSteps: 0, decodeMs: 0, decodeTokens: 0}
  const usage = {uncachedInputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0, outputTokens: 0,
    inputKnown: true, outputKnown: true, cacheKnown: true, partial: false}
  for (const turn of turns) {
    const calls = modelCalls(turn)
    const u = counters(turn,calls)
    const split = count(u.uncachedInputTokens) ?? (u.prompt_tokens===undefined?count(u.input_tokens):undefined)
    const input = count(u.prompt_tokens) ?? split ?? count(u.inputTokens)
    const out = count(u.completion_tokens) ?? count(u.output_tokens) ?? count(u.outputTokens)
    const manual = turn.compaction?.origin === 'manual' || /^\/compact(?:\s|$)/.test(turn.text?.trimStart() ?? '')
    const steps = calls.length || (count(u.model_steps) ?? count(u.modelRequestCount) ?? (input !== undefined || out !== undefined || (!manual && turn.state === 'completedSuccess') ? 1 : 0))
    if (steps === 0) continue
    sessionStats.turns++
    sessionStats.steps += steps
    const llm = number(u.total_time)
    sessionStats.llmMs += llm !== undefined ? llm * 1000 : calls.reduce((sum,call) => sum + (number(call.durationMs) ?? 0),0)
    const tool = number(u.tool_duration)
    sessionStats.toolMs += tool !== undefined ? tool * 1000 : (turn.tools ?? []).reduce((sum,item) =>
      sum + (item.started !== undefined && item.ended !== undefined ? number(item.ended - item.started) ?? 0 : 0),0)
    const ttft = number(u.time_to_first_token)
    if (ttft !== undefined) {
      sessionStats.ttftMs += ttft * 1000
      sessionStats.ttftSteps += count(u.ttft_steps) || 1
    } else for (const call of calls) {
      const wait = call.firstTokenAt === undefined ? undefined : number(call.firstTokenAt - call.startedAt)
      if (wait !== undefined) {
        sessionStats.ttftMs += wait
        sessionStats.ttftSteps++
      }
    }
    // Native runners can hand us the entire answer at once. Never infer
    // a decoder rate from the interval between receipt and process teardown.
    const rate = number(u.generation_tokens_per_second)
    const seconds = rate && out ? out / rate : steps === 1 ? number(u.generation_duration) : undefined
    if (seconds && out !== undefined) {
      sessionStats.decodeMs += seconds * 1000
      sessionStats.decodeTokens += out
    } else for (const call of calls) {
      const decode = call.firstTokenAt !== undefined && call.endedAt !== undefined ? number(call.endedAt - call.firstTokenAt) : undefined
      const tokens = count(call.usage?.completion_tokens)
      if (decode && tokens) {
        sessionStats.decodeMs += decode
        sessionStats.decodeTokens += tokens
      }
    }
    if (input === undefined) usage.inputKnown = false
    if (out === undefined) usage.outputKnown = false
    const details = u.prompt_tokens_details as Record<string, unknown> | undefined
    const read = count(details?.cached_tokens) ?? count(u.cached_tokens) ?? count(u.cache_read_input_tokens) ?? count(u.cacheReadTokens)
    const write = count(u.cache_creation_input_tokens) ?? count(u.cacheWriteTokens) ?? 0
    if(split!==undefined){
      usage.uncachedInputTokens+=split
      usage.cacheReadTokens+=read??0
      usage.cacheWriteTokens+=write
      if(read===undefined)usage.cacheKnown=false
    } else if (input === undefined || read === undefined || read + write > input) {
      usage.cacheKnown = false
      usage.uncachedInputTokens += input ?? 0
    } else {
      usage.cacheReadTokens += read
      usage.cacheWriteTokens += write
      usage.uncachedInputTokens += input - read - write
    }
    usage.outputTokens += out ?? 0
    usage.partial ||= u.partial === true || input === undefined || out === undefined
  }
  return {sessionStats, tokenUsage: usage}
}

function lastPrompt(u: Record<string, unknown>): number | undefined {
  const steps = count(u.model_steps) ?? count(u.modelRequestCount) ?? 1
  const last = count(u.last_prompt_tokens)
  if (last !== undefined || steps !== 1) return last
  // Anthropic splits fresh input from cached reads/writes. OpenAI prompt_tokens already includes them.
  const fresh = count(u.uncachedInputTokens) ?? count(u.input_tokens)
  return count(u.prompt_tokens) ?? count(u.inputTokens) ?? (fresh === undefined ? undefined :
    fresh + (count(u.cache_read_input_tokens) ?? count(u.cacheReadTokens) ?? 0)
      + (count(u.cache_creation_input_tokens) ?? count(u.cacheWriteTokens) ?? 0))
}

function contextUsage(turn: TurnReading) {
  const u = turn.usage ?? {}
  if (u.last_prompt_tokens !== undefined || !turn.modelCalls?.length) return u
  return modelCalls(turn).findLast(call=>call.usage && lastPrompt(call.usage)!==undefined)?.usage ?? u
}

export function lastContext(turn: TurnReading | undefined, catalog: ModelCatalog) {
  if (!turn) return undefined
  const capacity = count(catalog.find(model => model.id === turn.model && (!model.provider||!turn.provider||model.provider===turn.provider))?.contextWindow)
  if (!capacity) return undefined
  const u = contextUsage(turn)
  const prompt = lastPrompt(u)
  const output = count(u.last_completion_tokens) ?? ((count(u.model_steps) ?? count(u.modelRequestCount) ?? 1) === 1
    ? count(u.completion_tokens) ?? count(u.output_tokens) ?? count(u.outputTokens) : undefined)
  const after = turn.compaction?.status === 'success' ? count(turn.compaction.tokensAfter) : undefined
  if (after !== undefined && (turn.compaction?.origin === 'manual' || prompt === undefined || output === undefined)) {
    return { pressureTokens: after, contextWindow: capacity }
  }
  if (prompt === undefined || output === undefined) return undefined
  return {pressureTokens: prompt + output, contextWindow: capacity}
}

/** DSH 上下文面板的启发式口径（面板自带 ~ 前缀）：CJK 约 1 token/字，其余约 4 字符/token。 */
function textOf(value: unknown): string {
  if (typeof value === 'string') return value
  if (value === undefined || value === null) return ''
  try {
    return JSON.stringify(value)
  } catch {
    return ''
  }
}

export function estimateContextTokens(value: unknown): number {
  const text = textOf(value)
  if (!text) return 0
  let cjk = 0
  for (const ch of text) {
    if (/[㐀-䶿一-鿿豈-﫿＀-￯]/.test(ch)) cjk++
  }
  return Math.round(cjk + (text.length - cjk) / 4)
}

/**
 * DSH 原生 ContextMeter 的 contextBreakdown 投影：系统提示词 / 工具定义 / 对话消息。
 * 内核不上报拆分，这里按 DSH 面板同口径估算：消息与会话文本逐字估算，工具定义按
 * 去重工具数 × 中位 schema 尺寸，系统提示词取「末轮总输入 − 其余两项」的余量，
 * 保证三项之和与 provider 锚定的 prompt tokens 自洽。
 */
export function contextBreakdownOf(turns: readonly TurnReading[]) {
  const last = turns.at(-1)
  const usage = last && contextUsage(last)
  if (!last || !usage || (last.compaction?.status === 'success' && last.compaction.origin === 'manual')) return undefined
  const detail=(usage.contextBreakdown??usage.context_breakdown) as Record<string,unknown>|undefined
  if(detail){
    const systemTokens=count(detail.systemTokens ?? detail.system_tokens)
    const toolsTokens=count(detail.toolsTokens ?? detail.tools_tokens)
    const messageTokens=count(detail.messageTokens ?? detail.message_tokens)
    if(systemTokens!==undefined&&toolsTokens!==undefined&&messageTokens!==undefined)return {systemTokens,toolsTokens,messageTokens}
  }
  const prompt = lastPrompt(usage)
  if (prompt === undefined) return undefined
  const messageTokens = turns.reduce((sum, turn) =>
    sum + estimateContextTokens(turn.text) + estimateContextTokens(turn.answer) + estimateContextTokens(turn.reasoning)
      + (turn.tools ?? []).reduce((inner, tool) =>
        inner + estimateContextTokens(tool.input) + estimateContextTokens(tool.result)
          + estimateContextTokens(tool.summary) + estimateContextTokens(tool.inputText), 0), 0)
  const toolNames = new Set<string>()
  for (const turn of turns) {
    for (const tool of turn.tools ?? []) {
      if (tool.name) toolNames.add(tool.name)
    }
  }
  const toolsTokens = Math.min(prompt, toolNames.size * 400)
  const messages=Math.min(messageTokens,prompt-toolsTokens)
  return {systemTokens:prompt-messages-toolsTokens,toolsTokens,messageTokens:messages}
}

/** Stable identity while text streams. Only changed measurements invalidate these read-only projections. */
export function selectPerformance(chat: StatsChat, catalog: ModelCatalog) {
  function read(view: Snapshot) {
    const last = view.turns.at(-1)
    // 新一轮尚未返回 usage 时，沿用最近一次有测量值的上下文。
    const index=view.turns.findLastIndex(turn=>!!lastContext(turn,catalog))
    return {sessionId: view.sessionId, current: last && {id: last.id, started: last.started, ended: last.ended,
      running: last.state === 'running'}, ...projectPerformance(view.turns), contextPressure: lastContext(view.turns[index], catalog),
      contextBreakdown: contextBreakdownOf(view.turns.slice(0,index+1))}
  }
  let signature: string | undefined
  let previous: ReturnType<typeof read>
  return () => {
    const view = chat.getSnapshot()
    const last = view.turns.at(-1)
    const key = JSON.stringify([view.sessionId, view.turns.length, last?.id, last?.state, last?.ended,
      last?.started, last?.model, last?.provider, last?.usage, last?.modelCalls, last?.compaction, lastContext(last, catalog)?.contextWindow])
    if (key !== signature) {
      signature = key
      previous = read(view)
    }
    return previous
  }
}
