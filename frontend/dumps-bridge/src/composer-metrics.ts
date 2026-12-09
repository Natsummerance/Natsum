// Natsum → Dumps sessionStats, tokenUsage and contextPressure projections.
// Keep their counters disjoint. The controller persists one aggregate usage per turn.
export interface TurnReading {
  id: string
  model: string
  started: number
  firstToken?: number
  ended?: number
  state: string
  usage?: Record<string, unknown>
}
interface Snapshot { sessionId: string; turns: readonly TurnReading[] }
export interface StatsChat {
  subscribe(listener: () => void): () => void
  getSnapshot(): Snapshot
}
export type ModelCatalog = readonly { id: string; contextWindow?: number }[]

const number = (value: unknown): number | undefined =>
  typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : undefined
function count(value: unknown): number | undefined {
  const n = number(value)
  return n !== undefined && Number.isSafeInteger(n) ? n : undefined
}

/** Weighted throughput follows Dumps' deriveStats: only token/time pairs contribute. */
export function projectPerformance(turns: readonly TurnReading[]) {
  const sessionStats = {turns: 0, steps: 0, llmMs: 0, toolMs: 0, ttftMs: 0, ttftSteps: 0, decodeMs: 0, decodeTokens: 0}
  const usage = {uncachedInputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0, outputTokens: 0,
    inputKnown: true, outputKnown: true, cacheKnown: true, partial: false}
  for (const turn of turns) {
    const u = turn.usage ?? {}
    const input = count(u.prompt_tokens) ?? count(u.input_tokens)
    const out = count(u.completion_tokens) ?? count(u.output_tokens)
    const steps = count(u.model_steps) ?? (turn.state === 'completedSuccess' || input !== undefined || out !== undefined ? 1 : 0)
    if (steps === 0) continue
    sessionStats.turns++
    sessionStats.steps += steps
    sessionStats.llmMs += (number(u.total_time) ?? 0) * 1000
    sessionStats.toolMs += (number(u.tool_duration) ?? 0) * 1000
    const ttft = number(u.time_to_first_token)
    if (ttft !== undefined) {
      sessionStats.ttftMs += ttft * 1000
      sessionStats.ttftSteps += count(u.ttft_steps) || 1
    }
    // Native runners can hand us the entire answer at once. Never infer
    // a decoder rate from the interval between receipt and process teardown.
    const rate = number(u.generation_tokens_per_second)
    const seconds = rate && out ? out / rate : steps === 1 ? number(u.generation_duration) : undefined
    if (seconds && out !== undefined) {
      sessionStats.decodeMs += seconds * 1000
      sessionStats.decodeTokens += out
    }
    if (input === undefined) usage.inputKnown = false
    if (out === undefined) usage.outputKnown = false
    const details = u.prompt_tokens_details as Record<string, unknown> | undefined
    const read = count(details?.cached_tokens) ?? count(u.cached_tokens) ?? count(u.cache_read_input_tokens)
    const write = count(u.cache_creation_input_tokens) ?? 0
    if (input === undefined || read === undefined || read + write > input) {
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

export function lastContext(turn: TurnReading | undefined, catalog: ModelCatalog) {
  const u = turn?.usage
  if (!turn || !u) return undefined
  const steps = count(u.model_steps) ?? 1
  const prompt = count(u.last_prompt_tokens) ?? (steps === 1 ? count(u.prompt_tokens) : undefined)
  const output = count(u.last_completion_tokens) ?? (steps === 1 ? count(u.completion_tokens) : undefined)
  const capacity = count(catalog.find(model => model.id === turn.model)?.contextWindow)
  if (!capacity || prompt === undefined || output === undefined) return undefined
  return {pressureTokens: prompt + output, contextWindow: capacity}
}

/** Stable identity while text streams. Only changed measurements invalidate these read-only projections. */
export function selectPerformance(chat: StatsChat, catalog: ModelCatalog) {
  function read(view: Snapshot) {
    const last = view.turns.at(-1)
    return {sessionId: view.sessionId, current: last && {id: last.id, started: last.started, ended: last.ended,
      running: last.state === 'running'}, ...projectPerformance(view.turns), contextPressure: lastContext(last, catalog)}
  }
  let signature: string | undefined
  let previous: ReturnType<typeof read>
  return () => {
    const view = chat.getSnapshot()
    const last = view.turns.at(-1)
    const key = JSON.stringify([view.sessionId, view.turns.length, last?.id, last?.state, last?.ended,
      last?.usage, lastContext(last, catalog)?.contextWindow])
    if (key !== signature) {
      signature = key
      previous = read(view)
    }
    return previous
  }
}
