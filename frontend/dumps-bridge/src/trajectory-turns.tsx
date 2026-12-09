import { useMemo } from 'react'
import { projectTurns, type NatsumTurn } from './trajectory-projection.ts'
export { projectTurns, type NatsumTurn } from './trajectory-projection.ts'
import { DumpsTrajectory, type TrajectoryAdapter, type TrajectoryHostSnapshot } from './trajectory.tsx'

export interface DumpsTrajectoryFromTurnsProps {
  sessionId?: string
  turns?: readonly NatsumTurn[]
  /** Actual session-service connection state supplied by the host. */
  connected: boolean
}

export function createTurnsTrajectoryAdapter(sessionId: string, turns: readonly NatsumTurn[]): TrajectoryAdapter {
  const trajectory = projectTurns(turns)
  const snapshot: TrajectoryHostSnapshot = { connected: true, sessionId, trajectory,
    session: { openState: 'open', loadingOlder: false, hasMore: false } }
  return { getSnapshot: () => snapshot, subscribe: () => () => {} }
}

/** Provider summaries and dispatch events share the original Dumps ledger. */
export function DumpsTrajectoryFromTurns({ sessionId, turns, connected }: DumpsTrajectoryFromTurnsProps) {
  const result = useMemo(() => {
    if (!connected || !sessionId || !turns) return { adapter: undefined, error: undefined }
    try {
      const adapter = createTurnsTrajectoryAdapter(sessionId, turns)
      return { adapter, error: undefined }
    } catch (reason) { return { adapter: undefined, error: reason instanceof Error ? reason.message : String(reason) } }
  }, [connected, sessionId, turns])
  if (result.error) return <p role="alert">轨迹投影不可用：{result.error}</p>
  return <section>
    {result.adapter && <details><summary>会话轮次信息（摘要）</summary><ol>{turns?.map(turn =>
      <li key={turn.id}>{turn.model}{turn.effort ? ` · ${turn.effort}` : ''} · {turn.state}</li>)}</ol></details>}
    <DumpsTrajectory adapter={result.adapter} />
  </section>
}
