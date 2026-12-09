import { Service, type Context } from '@dumps/cordis'
import type { SlotScopeAdapter } from '../../references/dumps/packages/client/ui-slots/src/client/renderer.ts'
import { ConversationEventRegistry } from '../../references/dumps/packages/client/ui-conversation/src/client/conversation/event-registry.ts'
import { UserTextRegistry } from '../../references/dumps/packages/client/ui-conversation/src/client/conversation/user-text-registry.ts'
import type { DumpsModeAdapter } from './mode-controls.tsx'

class GoalConversationRegistries extends Service {
  readonly events: ConversationEventRegistry
  readonly userText: UserTextRegistry
  constructor(ctx: Context) {
    super(ctx, 'uiConversation')
    this.events = new ConversationEventRegistry(ctx)
    this.userText = new UserTextRegistry(ctx)
  }
}

/** Bind the original Goal plugin to the host's actual ModeAdapter capabilities. */
export function installGoalModeServices(ctx: Context, adapter: DumpsModeAdapter): SlotScopeAdapter {
  const listen = (fn: () => void) => adapter.subscribe(fn)
  const latest = () => adapter.getSnapshot()
  const sessionId = () => {
    const value = latest()
    return value.connected && value.sessionId ? value.sessionId : undefined
  }
  const projections = new Map<string, { getSnapshot: () => unknown; subscribe: typeof listen }>()
  let lastGoal: ReturnType<DumpsModeAdapter['getSnapshot']>['goal'] = undefined
  let lastGoalProjection: unknown
  const projection = (key: string) => {
    let source = projections.get(key)
    if (!source) {
      source = { getSnapshot: () => {
        const state = latest()
        if (!state.connected) return undefined
        if (key === 'goal') {
          if (state.goal === undefined || state.goal === null) return state.goal
          if (state.goal !== lastGoal) { lastGoal = state.goal; lastGoalProjection = { goal: state.goal } }
          return lastGoalProjection
        }
        if (key === 'plan') return state.plan
        if (key === 'permissions') return state.permissions
        return undefined
      }, subscribe: listen }
      projections.set(key, source)
    }
    return source
  }
  let lastSessionState: ReturnType<DumpsModeAdapter['getSnapshot']> | undefined
  let sessionSnapshot: { running: boolean | undefined; openState: string } = { running: undefined, openState: 'loading' }
  const session = {
    getSnapshot: () => {
      const state = latest()
      if (state !== lastSessionState) { lastSessionState = state; sessionSnapshot = { running: state.running, openState: state.connected ? 'open' : 'loading' } }
      return sessionSnapshot
    },
    subscribe: listen,
    projections: { faceOf: projection },
  }
  let cachedId: string | undefined
  let binding: { sessionId: string; ctx: Context; session: typeof session } | undefined
  let observedId = sessionId()
  ctx.effect(() => listen(() => {
    const id = sessionId()
    if (id !== observedId) { observedId = id; cachedId = undefined; binding = undefined }
  }), 'natsum-goal: session identity')
  const getBinding = (id: string) => {
    if (id !== sessionId()) return undefined
    if (cachedId !== id || !binding) { cachedId = id; binding = { sessionId: id, ctx, session } }
    return binding
  }
  const sessions = {
    binding: getBinding,
    async using<T>(id: string, _options: unknown, fn: (reference: { binding: NonNullable<ReturnType<typeof getBinding>> }) => Promise<T>): Promise<T> {
      const current = getBinding(id)
      if (!current) throw new Error('当前会话不可用')
      const result = await fn({ binding: current })
      if (getBinding(id) !== current) throw new Error('会话已切换')
      return result
    },
  }
  const unavailable = () => ({ ok: false as const, error: { code: 'unavailable', message: '当前目标操作不可用' } })
  const mutate = async (id: string, ref: { id: string; revision: number }, action: 'edit' | 'pause' | 'resume' | 'clear', objective?: string) => {
    const state = latest()
    if (!adapter.mutateGoal || state.locked || id !== sessionId() || state.goal?.id !== ref.id || state.goal.revision !== ref.revision) return unavailable()
    try { return await adapter.mutateGoal(id, ref, action, objective) }
    catch (reason) { return { ok: false as const, error: { code: 'transport-error', message: reason instanceof Error ? reason.message : String(reason) } } }
  }
  const goals = {
    get: async (id: string) => {
      const state = latest(), edge = state.goalActivation
      if (id !== sessionId() || !state.goal || !edge || edge.id !== state.goal.id || edge.revision !== state.goal.revision) return unavailable()
      return { ok: true as const, value: { ...state.goal, activation: edge.activation } }
    },
    edit: (id: string, ref: { id: string; revision: number }, input: { objective: string }) => mutate(id, ref, 'edit', input.objective),
    pause: (id: string, ref: { id: string; revision: number }) => mutate(id, ref, 'pause'),
    resume: (id: string, ref: { id: string; revision: number }) => mutate(id, ref, 'resume'),
    clear: (id: string, ref: { id: string; revision: number }) => mutate(id, ref, 'clear'),
  }
  const remote = { goals, $on: (event: string, callback: (value: unknown) => void) => {
    if (event !== 'goal/activation-changed') return () => {}
    let previous = latest().goalActivation
    return listen(() => {
      const state = latest(), next = state.goalActivation
      if (next === previous) return
      previous = next
      if (state.sessionId) callback({ sessionId: state.sessionId, ...(next ? { goal: next } : {}) })
    })
  } }
  const dictionaries = new Map<string, unknown>()
  const locale = { register: (name: string, value: unknown) => {
    if (dictionaries.has(name)) throw new Error(`重复语言命名空间：${name}`)
    dictionaries.set(name, value)
    return () => { if (dictionaries.get(name) === value) dictionaries.delete(name) }
  } }
  // These are the original operational registries, not fabricated results.
  ctx.provide('sessions', sessions)
  ctx.provide('remote', remote)
  ctx.provide('remote.goals', goals)
  ctx.provide('locale', locale)
  new GoalConversationRegistries(ctx)

  let lastKey: string | undefined
  let lastBinding: object | undefined
  const scope = () => {
    const key = sessionId()
    if (lastBinding && key === lastKey) return lastBinding
    lastKey = key
    lastBinding = key === undefined ? { key: undefined, hooks: {}, keyedHooks: {}, props: {} } : {
      key, ctx, hooks: { session }, keyedHooks: { projection }, props: { sessionId: key },
    }
    return lastBinding
  }
  const current = { getSnapshot: scope, subscribe: listen }
  return {
    current: current as SlotScopeAdapter['current'],
    bindingSource: target => {
      if (target !== undefined) throw new Error('未提供显式 Session 引用绑定。')
      return current as SlotScopeAdapter['current']
    },
    renderArea: (bound, props) => bound.key === undefined ? props.empty?.() ?? null : props.children,
  }
}
