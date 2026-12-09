import { Context } from '@dumps/cordis'
import { createContext, useContext, useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react'
import { SlotRegistry } from '../../references/dumps/packages/client/ui-renderer/src/client/registry.ts'
import { createSlotRenderer } from '../../references/dumps/packages/client/ui-renderer/src/client/scoped-slots.tsx'
import { installIconSprite } from '../../references/dumps/packages/client/ui-theme/src/client/icon-sprite.ts'
import { zh } from '../../references/dumps/packages/client/ui-trajectory/src/client/locales.ts'
import type { TrajectorySnapshot } from '../../references/dumps/packages/client/ui-trajectory/src/client/trajectory-contract.ts'
import type { TrajectoryTimelineMode } from '../../references/dumps/packages/client/ui-trajectory/src/client/timeline.ts'
import { TrajectoryView } from './TrajectoryViewBridge.tsx'

export interface TrajectoryHostSnapshot {
  connected: boolean
  sessionId?: string
  /** Exact original Dumps projection; absent until actually available. */
  trajectory?: TrajectorySnapshot
  session?: { openState: string; loadingOlder: boolean; hasMore: boolean }
}

export interface TrajectoryAdapter {
  getSnapshot(): TrajectoryHostSnapshot
  subscribe(listener: () => void): () => void
  loadOlder?(sessionId: string): Promise<boolean>
  loadImage?: ((attachment: unknown) => Promise<string>) & { peek: (attachment: unknown) => string | undefined }
  renderImages?: (name: string, owner: object, options?: object) => ReactNode
}

const absent: TrajectoryHostSnapshot = Object.freeze({ connected: false })
const offline = { getSnapshot: () => absent, subscribe: () => () => {} }
export const TrajectoryAdapterContext = createContext<TrajectoryAdapter | undefined>(undefined)
function useSource(adapter: TrajectoryAdapter | undefined) {
  return useMemo(() => adapter === undefined ? offline : {
    getSnapshot: () => adapter.getSnapshot(), subscribe: (listener: () => void) => adapter.subscribe(listener),
  }, [adapter])
}

export function TrajectorySeat({ t }: { t: (key: string, params?: Record<string, unknown>) => string }) {
  const adapter = useContext(TrajectoryAdapterContext)
  const source = useSource(adapter)
  const current = useSyncExternalStore(source.subscribe, source.getSnapshot, source.getSnapshot)
  const [actualDuration, setActualDuration] = useState(false)
  const [actualTime, setActualTime] = useState(false)
  if (!current.connected) return <p role="status">轨迹服务未连接</p>
  if (!current.sessionId || !current.session || !current.trajectory) return <p role="status">当前会话的轨迹数据不可用</p>
  if (current.session.hasMore && !adapter?.loadOlder) return <p role="status">轨迹历史读取服务不可用</p>
  const { sessionId, session, trajectory } = current
  const mode: TrajectoryTimelineMode = actualDuration ? actualTime ? 'actual' : 'duration' : actualTime ? 'time' : 'sequence'
  const noImage = Object.assign(() => Promise.reject(new Error('图片读取服务不可用')), { peek: () => undefined })
  return <section data-natsum-trajectory data-timeline-mode={mode}>
    <label>时间轴模式 <select aria-label="轨迹时间轴模式" value={mode} onChange={event => {
      const next = event.target.value as TrajectoryTimelineMode
      setActualDuration(next === 'duration' || next === 'actual')
      setActualTime(next === 'time' || next === 'actual')
    }}><option value="sequence">顺序</option><option value="duration">耗时</option><option value="time">时间</option><option value="actual">实际时间</option></select></label>
    {!adapter?.renderImages && <p role="status">轨迹图片视图未接入</p>}
    <TrajectoryView key={sessionId} t={t as never} natsumActualTime={actualTime}
      useSession={((selector: (value: typeof session) => unknown) => selector(session)) as never}
      useTrajectory={((selector: (value: typeof trajectory) => unknown) => selector(trajectory)) as never}
      useDuration={((selector: (value: boolean) => unknown) => selector(actualDuration)) as never}
      setActualDuration={setActualDuration} loadOlder={() => {
        if (!adapter?.loadOlder || adapter.getSnapshot().sessionId !== sessionId || !adapter.getSnapshot().connected) return Promise.reject(new Error('轨迹历史读取服务不可用'))
        return adapter.loadOlder(sessionId)
      }} loadImage={(adapter?.loadImage ?? noImage) as never} renderSlot={((name: string, owner: object, options?: object) => adapter?.renderImages?.(name, owner, options) ?? null) as never}
      viewRequest={null} completeViewRequest={() => {}} />
  </section>
}

/** Original trajectory renderer and timeline, attached through a Cordis slot. */
export function DumpsTrajectory({ adapter }: { adapter?: TrajectoryAdapter }) {
  const [tree, setTree] = useState<ReactNode>()
  const [error, setError] = useState<string>()
  useEffect(() => {
    const ctx = new Context()
    let cancelled = false
    void (async () => {
      try {
        await ctx.plugin(SlotRegistry).await()
        if (cancelled) return
        const slots = ctx.get('slots') as SlotRegistry
        slots.install(createSlotRenderer())
        const absentBinding = { hooks: {}, keyedHooks: {}, props: {} }
        const source = { getSnapshot: () => absentBinding, subscribe: () => () => {} }
        slots.installScope('session', { current: source, bindingSource: target => {
          if (target !== undefined) throw new Error('此宿主没有 Dumps Session 作用域。')
          return source
        }, renderArea: (_binding, props) => props.empty?.() ?? null })
        const revision = { revision: 0 }
        slots.installLocale({ getSnapshot: () => revision, subscribe: () => () => {}, bind: () => (key, params) => {
          let text = (zh as Record<string, string>)[key] ?? key
          for (const [name, value] of Object.entries(params ?? {})) text = text.replaceAll(`{${name}}`, String(value))
          return text
        } })
        installIconSprite(ctx, undefined)
        const register = (options: object, component: unknown) => (slots.register as (options: object, component: unknown) => () => void)(options, component)
        register({ name: 'root', children: { 'natsum.trajectory': { kind: 'single', scope: 'root' } } },
          ({ renderSlot }: { renderSlot: (key: string, owner: object) => ReactNode }) => renderSlot('natsum.trajectory', {}))
        register({ name: 'natsum.trajectory', locale: 'trajectory' }, TrajectorySeat)
        if (!cancelled) setTree(slots.renderSlot('root', {}))
      } catch (reason) { if (!cancelled) setError(reason instanceof Error ? reason.message : String(reason)) }
    })()
    return () => { cancelled = true; void ctx.fiber.dispose().catch(console.error) }
  }, [])
  if (error) return <div role="alert">轨迹插件不可用：{error}</div>
  return <TrajectoryAdapterContext.Provider value={adapter}>{tree}</TrajectoryAdapterContext.Provider>
}
