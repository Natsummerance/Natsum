import { useEffect, useMemo, useSyncExternalStore, type ComponentType } from 'react'
import { Context } from '@dumps/cordis'
import { installIconSprite } from '../../references/dumps/packages/client/ui-theme/src/client/icon-sprite.ts'
import { TerminalBody } from '../../references/dumps/packages/client/ui-sidebar-terminal/src/client/terminal.tsx'
import { zh } from '../../references/dumps/packages/client/ui-sidebar-terminal/src/client/locales.ts'
import './terminal-surface.css'

export type DumpsTerminalCall = (params: object) => Promise<{id: string; data: string; exited: boolean}>

type ScreenFrame = {revision: number; frame: {type: 'delta'; data: string}}
type ScreenState = {
  phase: 'closed' | 'creating' | 'connected' | 'failed'
  issue?: 'missingTerminal'
  error?: string
  writable?: boolean
  info?: {id: string; state: 'running' | 'exited'; cols: number; rows: number}
  environment?: {maxCols: number; maxRows: number; scrollback: number}
  render?: ScreenFrame
}

/** Adapt the Host's serial, drain-on-read transport to Dumps' acknowledged frames. */
function createTerminal(call: DumpsTerminalCall) {
  let state: ScreenState = {phase: 'closed', issue: 'missingTerminal'}
  const listeners = new Set<() => void>()
  let id: string | undefined
  let mounted = false
  let stopped = false
  let ended = false
  let timer: ReturnType<typeof setTimeout> | undefined
  let chain = Promise.resolve()
  let revision = 0
  const frames: string[] = []
  let pendingFrame = false
  const publish = (patch: Partial<ScreenState>) => {
    state = {...state, ...patch}
    if (mounted) for (const listener of listeners) listener()
  }
  const present = () => {
    if (pendingFrame || frames.length === 0 || !mounted) return
    pendingFrame = true
    publish({render: {revision: ++revision, frame: {type: 'delta', data: frames[0]!}}})
  }
  const enqueue = (operation: () => Promise<void>) => {
    chain = chain.then(operation).catch(() => {
      if (timer) clearTimeout(timer)
      timer = undefined
      if (mounted && !stopped) publish({phase: 'failed', error: '终端服务连接失败', writable: false})
    })
  }
  const schedule = () => {
    if (!mounted || stopped || !id || timer) return
    timer = setTimeout(() => {
      timer = undefined
      if (mounted && !stopped && id) request({op: 'poll', id})
    }, 120)
  }
  const receive = (result: {id: string; data: string; exited: boolean}) => {
    if (!result || typeof result.id !== 'string' || !result.id || typeof result.data !== 'string' || typeof result.exited !== 'boolean') throw new Error('invalid terminal response')
    if (id && id !== result.id) throw new Error('terminal id mismatch')
    id = result.id
    ended = result.exited
    if (ended && timer) { clearTimeout(timer); timer = undefined }
    if (result.data) frames.push(result.data)
    if (!mounted || stopped) return
    const info = state.info ?? {id, state: 'running' as const, cols: 80, rows: 24}
    publish({phase: 'connected', issue: undefined, error: undefined, writable: !result.exited,
      info: {...info, id, state: result.exited ? 'exited' : 'running'},
      environment: {maxCols: 500, maxRows: 200, scrollback: 10000}})
    present()
    if (!result.exited) schedule()
  }
  const request = (params: object) => enqueue(async () => {
    if (!mounted || stopped || ended) return
    receive(await call(params))
  })
  const start = () => {
    if (!mounted || stopped || state.phase === 'creating') return
    if (timer) clearTimeout(timer)
    timer = undefined
    const previous = id
    publish({phase: 'creating', issue: undefined, error: undefined, writable: false, info: undefined, render: undefined})
    frames.length = 0
    pendingFrame = false
    enqueue(async () => {
      if (previous && !ended) await call({op: 'close', id: previous})
      id = undefined
      ended = false
      if (!mounted || stopped) return
      receive(await call({op: 'start', cols: 80, rows: 24}))
    })
  }
  const model = {
    mount() {
      mounted = true
      stopped = false
      return () => {
        mounted = false
        stopped = true
        if (timer) clearTimeout(timer)
        timer = undefined
        // The start call may still be in flight; enqueue close after it.
        enqueue(async () => { if (id) { const old = id; id = undefined; await call({op: 'close', id: old}) } })
      }
    },
    connect() { if (id) request({op: 'poll', id}) },
    refresh() { if (id) request({op: 'poll', id}) },
    write(data: string) { if (id && state.writable && data) request({op: 'input', id, data}) },
    resize(cols: number, rows: number) {
      if (!id || !state.writable || !Number.isInteger(cols) || !Number.isInteger(rows)) return
      if (state.info?.cols === cols && state.info.rows === rows) return
      if (state.info) publish({info: {...state.info, cols, rows}})
      request({op: 'resize', id, cols, rows})
    },
    acknowledge(value: number) {
      if (!pendingFrame || value !== state.render?.revision) return
      frames.shift()
      pendingFrame = false
      present()
    },
  }
  return {model, start, subscribe(listener: () => void) { listeners.add(listener); return () => listeners.delete(listener) }, getSnapshot: () => state}
}

/** Original Dumps TerminalBody, created only when its native new-terminal button is clicked. */
export function DumpsTerminal({call}: {call: DumpsTerminalCall}) {
  const terminal = useMemo(() => createTerminal(call), [call])
  useEffect(() => {
    const ctx = new Context()
    installIconSprite(ctx, undefined)
    return () => { void ctx.fiber.dispose().catch(() => {}) }
  }, [])
  const Body = TerminalBody as ComponentType<any>
  const t = (key: keyof typeof zh, values?: Record<string, string>) => {
    let text: string = key === 'missingTerminal' ? '点击新建终端以启动。' : zh[key] ?? key
    if (values) for (const [name, value] of Object.entries(values)) text = text.replaceAll(`{${name}}`, value)
    return text
  }
  return <div className="natsum-dumps-terminal" data-natsum-dumps-terminal>
    <Body t={t} view={() => terminal.model}
      useTerminal={() => useSyncExternalStore(terminal.subscribe, terminal.getSnapshot, terminal.getSnapshot)}
      useTabInfo={() => ({tab: {id: 'natsum-terminal', visible: true, actions: {openTab: terminal.start}}})}
      useTheme={(select: (theme: object) => unknown) => select({fontFamilies: {terminal: ''}, fontSizes: {terminal: 13}})} />
  </div>
}
