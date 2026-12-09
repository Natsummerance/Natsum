import * as React from 'react'

/** The public surface of Dumps' real AppWebEntry, supplied by the carrier. */
export interface DumpsEntry {
  run(onFailure?: (reason: unknown) => void): Promise<void>
  dispose(): Promise<void>
}

export type DumpsEntryConstructor = new (container: HTMLElement) => DumpsEntry

export interface DumpsRuntime {
  /** Compiled @dumps/dumps-client-web AppWebEntry from the matching build. */
  Entry: DumpsEntryConstructor
  /** Identity actually exported by the ui-react platform row in that build. */
  platformReact: typeof React
  /** Check the real configured transport, without creating a session or job. */
  checkConnection: (signal: AbortSignal) => Promise<void>
}

export type DumpsBridgeState =
  | { status: 'unavailable'; reason: string }
  | { status: 'connecting' }
  | { status: 'starting' }
  | { status: 'running' }
  | { status: 'failed'; reason: string }

export interface DumpsEmbeddedRootProps {
  /** Undefined means no real Dumps bootstrap/transport has been configured. */
  runtime?: DumpsRuntime
  onStateChange?: (state: DumpsBridgeState) => void
  className?: string
}

const consumedLoaders = new WeakSet<object>()

function errorText(reason: unknown): string {
  return reason instanceof Error ? reason.message : String(reason)
}

/**
 * Embed the upstream app, not an imitation of individual Cordis plugins.
 * A carrier must install Dumps' matching boot globals before providing runtime.
 */
export function DumpsEmbeddedRoot({ runtime, onStateChange, className }: DumpsEmbeddedRootProps) {
  const root = React.useRef<HTMLDivElement>(null)
  const callback = React.useRef(onStateChange)
  callback.current = onStateChange
  const [state, setState] = React.useState<DumpsBridgeState>({
    status: 'unavailable', reason: 'Dumps 启动环境和真实连接尚未配置。',
  })

  React.useEffect(() => {
    let cancelled = false
    let settled = false
    let entry: DumpsEntry | undefined
    const abort = new AbortController()
    const update = (next: DumpsBridgeState) => {
      if (cancelled) return
      setState(next)
      callback.current?.(next)
    }
    if (!runtime) {
      update({ status: 'unavailable', reason: 'Dumps 启动环境和真实连接尚未配置。' })
      return () => { cancelled = true; abort.abort() }
    }

    // Deferring startup also allows React Strict Mode's rehearsal cleanup to
    // finish without consuming Dumps' one-shot module loader.
    const timer = setTimeout(() => {
      void (async () => {
        try {
          if (runtime.platformReact !== React) throw new Error('Dumps 与宿主的 React 实例不一致，无法安全嵌入。')
          const globals = globalThis as { __ModuleLoader__?: unknown; __DUMPS_BOOT__?: unknown }
          const loader = globals.__ModuleLoader__
          if ((typeof loader !== 'object' && typeof loader !== 'function') || loader === null || globals.__DUMPS_BOOT__ == null) {
            throw new Error('缺少 Dumps 原生模块加载器或启动清单。')
          }
          update({ status: 'connecting' })
          await runtime.checkConnection(abort.signal)
          if (cancelled) return
          if (consumedLoaders.has(loader)) throw new Error('Dumps 模块加载器已使用；重新打开页面后才能启动。')
          const container = root.current
          if (!container) return
          consumedLoaders.add(loader)
          update({ status: 'starting' })
          entry = new runtime.Entry(container)
          let failed = false
          await entry.run((reason) => {
            failed = true
            update({ status: 'failed', reason: errorText(reason) })
          })
          if (!failed) update({ status: 'running' })
        } catch (reason) {
          update({ status: 'failed', reason: errorText(reason) })
        } finally {
          // Upstream run() does not support cancellation; defer disposal until
          // it settles so activation and teardown cannot race each other.
          settled = true
          if (cancelled && entry) await entry.dispose().catch(console.error)
        }
      })()
    }, 0)
    return () => {
      cancelled = true
      clearTimeout(timer)
      abort.abort()
      // If run is pending, its finally handler owns disposal.
      if (settled && entry) void entry.dispose().catch(console.error)
    }
  }, [runtime])

  return (
    <div className={className} data-dumps-state={state.status}>
      <div ref={root} />
      {(state.status === 'unavailable' || state.status === 'failed') && (
        <div role="status">{state.reason}</div>
      )}
    </div>
  )
}
