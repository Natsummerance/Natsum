import { parentPort, workerData } from 'node:worker_threads'
import { NatsumStore } from '../src/index.mjs'

try {
  const store = new NatsumStore(workerData.path)
  try {
    const session = store.createSession({ requestId: 'session-request', workspace: '/test/workspace', executor: 'codex' })
    const job = store.createJob({ sessionId: session.sessionId, request: workerData.request })
    for (let n = 0; n < 10; n++) store.appendEvent({
      eventId: `worker-${workerData.number}-${n}`, jobId: job.jobId, sessionId: session.sessionId,
      occurredAt: '2026-01-01T00:00:00.000Z', executor: 'codex', kind: 'text', durability: 'committed', data: { worker: workerData.number, n },
    })
    const shared = store.appendEvent({
      eventId: 'same-event', jobId: job.jobId, sessionId: session.sessionId,
      occurredAt: '2026-01-01T00:00:00.000Z', executor: 'codex', kind: 'text', durability: 'unknown', data: { content: 'one event' },
    })
    parentPort.postMessage({ sessionId: session.sessionId, jobId: job.jobId, sharedSequence: shared.sequence })
  } finally { store.close() }
} catch (error) { parentPort.postMessage({ error: `${error.code ?? error.name}: ${error.message}` }) }
