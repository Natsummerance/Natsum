// Adapted from Dumps trajectory-tool-definition.ts and trajectory-snapshot-builder.ts.
// A local turn has model-level totals and individual dispatches, but no prompt snapshots.
import { PartialArguments } from '../upstream/packages/util/values/src/index.ts'
import type { TrajectorySnapshot } from '../../references/dumps/packages/client/ui-trajectory/src/client/trajectory-contract.ts'
import type { StartedToolCall, ToolResultNode } from '../../references/dumps/packages/client/ui-conversation/src/client/contract/records.ts'
import { projectPerformance } from './composer-metrics.ts'

interface Dispatch {
  id: string
  name: string
  summary: string
  started: number
  ended?: number
  result?: string
  state: 'running' | 'succeeded' | 'failed' | 'denied' | 'cancelled'
  parent?: string | null
  depth?: number
  step?: number
  executor?: string
  model?: string
}

export interface NatsumTurn {
  id: string
  text: string
  answer: string
  reasoning: string
  model: string
  effort?: string
  started: number
  firstToken?: number
  ended?: number
  state: 'running' | 'completedSuccess' | 'completedInterrupted' | 'failed'
  usage?: Record<string, unknown>
  tools?: readonly Dispatch[]
}

const stamp = (value?: number) => typeof value === 'number' && Number.isFinite(value) ? value : null
const stepNumber = (event: Dispatch) => Number.isSafeInteger(event.step) && event.step! > 0 ? event.step! : 0

function dispatches(events: readonly Dispatch[], turn: number, nextSeq: () => number) {
  // Host events arrive in first-dispatch order. Link only to an earlier parent,
  // so truncated histories retain orphaned calls and cannot introduce cycles.
  const children = new Map<string, Dispatch[]>()
  const groups = new Map<number, Dispatch[]>()
  for (const event of events) {
    const siblings = event.parent ? children.get(event.parent) : undefined
    if (siblings) siblings.push(event)
    else {
      const step = stepNumber(event)
      const group = groups.get(step)
      if (group) group.push(event)
      else groups.set(step, [event])
    }
    children.set(event.id, [])
  }

  // The backend sends bounded summaries, never the original argument payload.
  // Keep the label explicit, also inside the original JSON inspector.
  function head(event: Dispatch) {
    const argsRaw = JSON.stringify({summary: event.summary, executor: event.executor, model: event.model})
    return {kind: 'tool-call' as const, callId: event.id, name: event.name, argsRaw}
  }

  function block(event: Dispatch): StartedToolCall | ToolResultNode {
    const { callId, name, argsRaw } = head(event)
    const subCalls = (children.get(callId) ?? []).map(block)
    const shared = {
      callId, name, subCalls, args: PartialArguments.fromText(argsRaw),
      ...(event.parent ? {parentCallId: event.parent} : {}),
    }
    const start = stamp(event.started)
    if (event.state === 'running') {
      return { ...shared, phase: 'start', argsRaw, time: start ?? Number.NaN, turn, step: stepNumber(event) }
    }
    const isError = event.state !== 'succeeded'
    return {
      ...shared, kind: 'tool-result', seq: nextSeq(), time: stamp(event.ended) ?? Number.NaN,
      call: {name, argsRaw}, callTime: start, isError,
      content: event.result === undefined ? [] : [{type: 'text', text: event.result}],
      ...(isError ? {error: {name, code: event.state, reason: event.result}} : {}),
      meta: {state: event.state, depth: event.depth, executor: event.executor, model: event.model},
    }
  }
  return {groups, head, block}
}

function trajectoryUsage(turn: NatsumTurn) {
  const { tokenUsage: usage } = projectPerformance([turn])
  return {
    ...turn.usage,
    ...(usage.inputKnown ? {inputTokens: usage.uncachedInputTokens} : {}),
    ...(usage.outputKnown ? {outputTokens: usage.outputTokens} : {}),
    ...(usage.cacheKnown ? {cacheReadTokens: usage.cacheReadTokens, cacheWriteTokens: usage.cacheWriteTokens} : {}),
  }
}

export function projectTurns(turns: readonly NatsumTurn[]): TrajectorySnapshot {
  const eventNodes: TrajectorySnapshot['eventNodes'][number][] = []
  const runningCalls: StartedToolCall[] = []
  let partial: TrajectorySnapshot['partial'] = null
  let sequence = 0
  const nextSeq = () => ++sequence
  const running = turns.filter(turn => turn.state === 'running')
  if (running.length > 1 || (running.length === 1 && turns.at(-1)?.state !== 'running')) {
    throw new Error('当前轨迹适配器要求最多一个运行中轮次，且必须位于最后。')
  }
  turns.forEach((turn, index) => {
    const turnNumber = index + 1
    eventNodes.push({kind: 'user', seq: nextSeq(), time: Number.NaN, content: [{type: 'text', text: turn.text}], source: undefined})
    const {groups, head, block} = dispatches(turn.tools ?? [], turnNumber, nextSeq)
    function appendResults(events: readonly Dispatch[]) {
      for (const event of events) {
        const node = block(event)
        if ('kind' in node) eventNodes.push(node)
        else runningCalls.push(node)
      }
    }
    // Pair each actual model step with its tool calls. Per-step assistant end
    // times are not exposed, so do not substitute the first dispatch time.
    for (const [step, events] of groups) {
      if (!step) continue
      eventNodes.push({kind: 'assistant', seq: nextSeq(), time: Number.NaN, turn: turnNumber, step,
        blocks: events.map(head)})
      appendResults(events)
    }
    const unnumbered = groups.get(0) ?? []
    const blocks = [
      ...(turn.reasoning ? [{kind: 'reasoning' as const, text: turn.reasoning}] : []),
      ...(turn.answer ? [{kind: 'text' as const, text: turn.answer}] : []),
      ...unnumbered.map(head),
    ]
    const start = stamp(turn.started)
    const first = stamp(turn.firstToken)
    if (turn.state === 'running' && unnumbered.length === 0) {
      partial = {turn: turnNumber, step: 0, blocks, timing: {stepStartTime: start, firstTokenTime: first}}
      return
    }
    const end = stamp(turn.ended) ?? Number.NaN
    eventNodes.push({kind: 'assistant', seq: nextSeq(), time: end, turn: turnNumber, step: 0, blocks,
      timing: {stepStartTime: start, firstTokenTime: first, completedTime: end},
      ...(turn.state === 'completedInterrupted' ? {interrupted: true as const} : {}),
      ...(turn.usage === undefined ? {} : {usage: trajectoryUsage(turn)}),
    })
    appendResults(unnumbered)
  })
  return {eventNodes, eventLocations: new Map(), requests: [], callSchemas: new Map(), partial, runningCalls}
}
