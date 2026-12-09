import { Context } from '@dumps/cordis'
import { createContext, useContext, useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react'
import type { SlotScopeAdapter } from '../../references/dumps/packages/client/ui-slots/src/client/renderer.ts'
import { SlotRegistry } from '../../references/dumps/packages/client/ui-renderer/src/client/registry.ts'
import { createSlotRenderer } from '../../references/dumps/packages/client/ui-renderer/src/client/scoped-slots.tsx'
import { installIconSprite } from '../../references/dumps/packages/client/ui-theme/src/client/icon-sprite.ts'
import { zh as planZh } from '../../references/dumps/packages/client/ui-plan/src/client/locales.ts'
import { zh as goalZh } from '../../references/dumps/packages/client/ui-goal/src/client/locales.ts'
import { accessZh } from '../../references/dumps/packages/client/ui-permission-presets/src/client/locales.ts'
import { zh as trajectoryZh } from '../../references/dumps/packages/client/ui-trajectory/src/client/locales.ts'
import { activateDumpsGoalPlugin, type NativePluginActivation } from './native-goal-plugin.ts'
import { ModeAdapterContext, PlanSeat, GoalSeat, PermissionSeat, TeamSeat, type DumpsModeAdapter } from './mode-controls.tsx'
import { TrajectoryAdapterContext, TrajectorySeat, type TrajectoryAdapter } from './trajectory.tsx'
import { createTurnsTrajectoryAdapter, type NatsumTurn } from './trajectory-turns.tsx'
import { installGoalModeServices } from './goal-mode-services.tsx'
import type { NatsumPluginEnabled } from './plugin-types.ts'
import { ManualGoalPauseContext } from './manual-goal-context.ts'
import './dumps-theme.css'

export interface DumpsPluginSurfaceProps {
  modeAdapter?: DumpsModeAdapter
  trajectoryAdapter?: TrajectoryAdapter
  sessionId?: string
  turns?: readonly NatsumTurn[]
  connected: boolean
  enabled?: NatsumPluginEnabled
  /** Install real Cordis services before activating native plugins; never provide simulated services in production. */
  installServices?: (context: Context) => void | (() => void | Promise<void>) | Promise<void | (() => void | Promise<void>)>
  /** Real session-scope adapter; omit until the host owns a working session binding. */
  sessionScope?: SlotScopeAdapter
  onNativeGoalStatus?: (status: 'active' | 'unavailable' | 'disabled', missing?: readonly string[]) => void
}

const NativeGoal = createContext({ active: false, enabled: false })
const Enabled = createContext<NatsumPluginEnabled>({})
function Root({ renderSlot }: { renderSlot: (key: string, owner: object) => ReactNode }) {
  const native = useContext(NativeGoal)
  const enabled = useContext(Enabled)
  return <>
    {enabled['ui-goal'] === false ? null : native.active ? <fieldset disabled={!native.enabled} style={{ border: 0, padding: 0, margin: 0 }}>{renderSlot('conversation.input.dock', {})}</fieldset> : renderSlot('natsum.mode.goal', {})}
    {enabled['ui-plan'] === false ? null : renderSlot('natsum.mode.plan', {})}
    {enabled['ui-permission-presets'] === false ? null : renderSlot('natsum.mode.permission', {})}
    {enabled['ui-trajectory'] === false ? null : renderSlot('natsum.trajectory', {})}
  </>
}

/** One Cordis context and slot registry for the combined mode and trajectory surfaces. */
export function DumpsPluginSurface({ connected, enabled = {}, sessionId, turns, modeAdapter, trajectoryAdapter, installServices, sessionScope, onNativeGoalStatus }: DumpsPluginSurfaceProps) {
  const [tree, setTree] = useState<ReactNode>()
  const [nativeGoal, setNativeGoal] = useState(false)
  const [error, setError] = useState<string>()
  const statusCallback = useMemo(() => ({ current: onNativeGoalStatus }), [])
  statusCallback.current = onNativeGoalStatus
  const projected = useMemo(() => {
    if (!connected || enabled['ui-trajectory'] === false) return { adapter: undefined, error: undefined }
    if (trajectoryAdapter) return { adapter: trajectoryAdapter, error: undefined }
    if (!sessionId || !turns) return { adapter: undefined, error: undefined }
    try { return { adapter: createTurnsTrajectoryAdapter(sessionId, turns), error: undefined } }
    catch (reason) { return { adapter: undefined, error: reason instanceof Error ? reason.message : String(reason) } }
  }, [connected, enabled['ui-trajectory'], sessionId, turns, trajectoryAdapter])
  const modeSource = useMemo(() => modeAdapter ? {
    getSnapshot: () => { const state = modeAdapter.getSnapshot(); return state.connected && !state.locked }, subscribe: (listener: () => void) => modeAdapter.subscribe(listener),
  } : { getSnapshot: () => false, subscribe: () => () => {} }, [modeAdapter])
  const modeState = useSyncExternalStore(modeSource.subscribe, modeSource.getSnapshot, modeSource.getSnapshot)
  const goalEnabled = enabled['ui-goal'] !== false
  useEffect(() => {
    const ctx = new Context()
    setTree(undefined)
    setNativeGoal(false)
    setError(undefined)
    let cancelled = false
    let settled = false
    let disposed = false
    let failed = false
    let releaseServices: void | (() => void | Promise<void>)
    let native: NativePluginActivation | undefined
    const dispose = async () => {
      if (disposed) return
      disposed = true
      try { if (native?.status === 'active') await native.dispose() }
      finally { try { await releaseServices?.() } finally { await ctx.fiber.dispose() } }
    }
    void (async () => {
      try {
        await ctx.plugin(SlotRegistry).await()
        if (cancelled) return
        const slots = ctx.get('slots') as SlotRegistry
        slots.install(createSlotRenderer())
        const automaticScope = goalEnabled && connected && modeAdapter && !installServices ? installGoalModeServices(ctx, modeAdapter) : undefined
        const effectiveScope = sessionScope ?? automaticScope
        const absent = { hooks: {}, keyedHooks: {}, props: {} }
        const absentSource = { getSnapshot: () => absent, subscribe: () => () => {} }
        slots.installScope('session', effectiveScope ?? { current: absentSource, bindingSource: target => {
          if (target !== undefined) throw new Error('此宿主没有 Dumps Session 作用域。')
          return absentSource
        }, renderArea: (_binding, props) => props.empty?.() ?? null })
        const dictionaries: Record<string, Record<string, string>> = { plan: planZh, goal: goalZh, permission: accessZh, trajectory: trajectoryZh }
        const revision = { revision: 0 }
        slots.installLocale({ getSnapshot: () => revision, subscribe: () => () => {}, bind: namespace => (key, params) => {
          let text = dictionaries[namespace]?.[key] ?? key
          for (const [name, value] of Object.entries(params ?? {})) text = text.replaceAll(`{${name}}`, String(value))
          return text
        } })
        installIconSprite(ctx, undefined)
        const register = (options: object, component: unknown) => (slots.register as (options: object, component: unknown) => () => void)(options, component)
        register({ name: 'root', children: {
          'natsum.mode.goal': { kind: 'single', scope: 'root' },
          'natsum.mode.plan': { kind: 'single', scope: 'root' },
          'natsum.mode.permission': { kind: 'single', scope: 'root' },
          'natsum.trajectory': { kind: 'single', scope: 'root' },
          'conversation.input.dock': { kind: 'list', scope: 'session' },
          'conversation.chat.node': { kind: 'keyed', scope: 'session' },
          'conversation.user.text.node': { kind: 'keyed', scope: 'session' },
        } }, Root)
        register({ name: 'natsum.mode.plan', locale: 'plan' }, PlanSeat)
        register({ name: 'natsum.mode.goal', locale: 'goal' }, GoalSeat)
        register({ name: 'natsum.mode.permission', locale: 'permission' }, PermissionSeat)
        register({ name: 'natsum.trajectory', locale: 'trajectory' }, TrajectorySeat)
        if (connected) releaseServices = await installServices?.(ctx)
        if (cancelled) return
        native = !goalEnabled ? { status: 'unavailable', missing: ['disabled'] } : connected ? await activateDumpsGoalPlugin(ctx) : { status: 'unavailable', missing: ['connection'] }
        if (cancelled) return
        statusCallback.current?.(!goalEnabled ? 'disabled' : native.status, native.status === 'unavailable' ? native.missing : undefined)
        setNativeGoal(native.status === 'active' && effectiveScope !== undefined)
        setTree(slots.renderSlot('root', {}))
      } catch (reason) { failed = true; if (!cancelled) setError(reason instanceof Error ? reason.message : String(reason)) }
      finally {
        settled = true
        if (cancelled || failed) await dispose()
      }
    })()
    return () => {
      cancelled = true
      // Async initialization owns teardown until it settles.
      if (settled) void dispose().catch(console.error)
    }
  }, [connected, goalEnabled, installServices, modeAdapter, sessionScope, statusCallback])
  if (error) return <p role="alert">Dumps 插件不可用：{error}</p>
  return <div className="natsum-dumps-theme"><ModeAdapterContext.Provider value={connected ? modeAdapter : undefined}>
    <TrajectoryAdapterContext.Provider value={projected.adapter}>
      <ManualGoalPauseContext.Provider value={Boolean(connected && modeAdapter?.mutateGoal)}><NativeGoal.Provider value={{ active: connected && nativeGoal, enabled: connected && modeState }}><Enabled.Provider value={enabled}>
        {(!connected || (!modeState && !nativeGoal)) ? <p role="status">模式服务未连接</p> : null}
        {projected.error && <p role="alert">轨迹投影不可用：{projected.error}</p>}
        {connected && !trajectoryAdapter && turns && projected.adapter && <details>
          <summary>会话轮次信息（摘要）</summary>
          <ol>{turns.map(turn => <li key={turn.id}>{turn.model}{turn.effort ? ` · ${turn.effort}` : ''} · {turn.state}</li>)}</ol>
        </details>}
        {connected && <TeamSeat key={sessionId} lastModel={turns?.at(-1)?.model}/>}
        {tree}
      </Enabled.Provider></NativeGoal.Provider></ManualGoalPauseContext.Provider>
    </TrajectoryAdapterContext.Provider>
  </ModeAdapterContext.Provider></div>
}

export { ComposerPermission, ConversationTeam, ConversationBadges, ConversationMenu } from './mode-controls.tsx'
