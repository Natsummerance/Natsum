import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Worker } from 'node:worker_threads'
import { spawnSync } from 'node:child_process'
import { DatabaseSync } from 'node:sqlite'
import { NatsumStore } from '../src/index.mjs'

const request = (requestId = 'job-request') => ({
  requestId, workspace: '/test/workspace', task: 'test task', model: { id: 'model', provider: 'provider', effort: 'high' },
  executor: 'codex', requiredCapabilities: [], allowedActions: [], allowRemote: false,
})

async function temporary(t) {
  const dir = await mkdtemp(join(tmpdir(), 'natsum-store-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  return join(dir, 'store.sqlite')
}
const isCode = code => error => error?.code === code

test('session and job creation are durable, globally idempotent, and reject conflicts', async t => {
  const path = await temporary(t), store = new NatsumStore(path)
  const s = store.createSession({ requestId: 'session-request', workspace: '/test/workspace', executor: 'codex' })
  assert.deepEqual(store.createSession({ executor: 'codex', workspace: '/test/workspace', requestId: 'session-request' }), s)
  assert.throws(() => store.createSession({ requestId: 'session-request', workspace: '/other', executor: 'codex' }), isCode('IDEMPOTENCY_CONFLICT'))
  const job = store.createJob({ sessionId: s.sessionId, request: request() })
  assert.equal(job.state, 'queued')
  assert.equal(store.createJob({ sessionId: s.sessionId, request: { ...request(), model: { effort: 'high', provider: 'provider', id: 'model' } } }).jobId, job.jobId)
  assert.throws(() => store.createJob({ sessionId: s.sessionId, request: { ...request(), task: 'different' } }), isCode('IDEMPOTENCY_CONFLICT'))
  assert.throws(() => store.createJob({ sessionId: s.sessionId, request: request('session-request') }), isCode('IDEMPOTENCY_CONFLICT'))
  assert.throws(() => store.createJob({ sessionId: s.sessionId, request: { ...request('bad-workspace'), workspace: '/other' } }), isCode('SESSION_CONFLICT'))
  assert.equal(store.listEvents(s.sessionId).length, 1)
  store.close()
  const reopened = new NatsumStore(path)
  assert.equal(reopened.getSession(s.sessionId).sessionId, s.sessionId)
  assert.deepEqual(reopened.getJob(job.jobId), job)
  assert.deepEqual(reopened.listSessions({ workspace: '/test/workspace' }), [s])
  assert.deepEqual(reopened.listSessions({ workspace: '/other' }), [])
  assert.deepEqual(reopened.listJobs(s.sessionId), [job])
  assert.deepEqual(reopened.listJobs(s.sessionId, { offset: 1 }), [])
  assert.throws(() => reopened.listSessions({ limit: 0 }), isCode('INVALID_INPUT'))
  reopened.close()
})

test('events preserve sequence, exact idempotence, payload and scoped identities', async t => {
  const store = new NatsumStore(await temporary(t))
  t.after(() => store.close())
  const s = store.createSession({ requestId: 's', workspace: '/test/workspace', executor: 'codex' })
  const j = store.createJob({ sessionId: s.sessionId, request: request() })
  const event = { eventId: 'event-1', jobId: j.jobId, sessionId: s.sessionId, occurredAt: '2026-01-01T00:00:00.000Z', executor: 'codex', kind: 'text', durability: 'transient', data: { text: 'a', items: [1, null] } }
  const saved = store.appendEvent(event)
  assert.equal(saved.sequence, 2)
  assert.deepEqual(store.appendEvent({ ...event, data: { items: [1, null], text: 'a' } }), saved)
  assert.throws(() => store.appendEvent({ ...event, data: { text: 'different' } }), isCode('IDEMPOTENCY_CONFLICT'))
  assert.throws(() => store.appendEvent({ ...event, eventId: 'wrong-executor', executor: 'pi' }), isCode('SESSION_CONFLICT'))
  assert.throws(() => store.appendEvent({ ...event, eventId: 'state', kind: 'state' }), isCode('INVALID_INPUT'))
  assert.throws(() => store.appendEvent({ ...event, eventId: 'undefined', data: { x: undefined } }), isCode('INVALID_INPUT'))
  const next = store.appendEvent({ ...event, eventId: 'event-2', kind: 'gap', data: { reason: 'upstream disconnected' } })
  assert.equal(next.sequence, 3)
  assert.deepEqual(store.listEvents(s.sessionId, { after: 1, limit: 1 }), [saved])
  assert.deepEqual(store.listEvents(s.sessionId).map(e => e.sequence), [1, 2, 3])
})

test('cancellation remains cancelling until explicitly confirmed; replays do not duplicate', async t => {
  const store = new NatsumStore(await temporary(t))
  t.after(() => store.close())
  const s = store.createSession({ requestId: 's', workspace: '/test/workspace', executor: 'codex' })
  const j = store.createJob({ sessionId: s.sessionId, request: request() })
  store.transitionJob({ jobId: j.jobId, eventId: 'starting', state: 'starting' })
  store.transitionJob({ jobId: j.jobId, eventId: 'running', state: 'running' })
  const cancelledRequest = store.requestCancel({ jobId: j.jobId, requestId: 'cancel-1' })
  assert.equal(cancelledRequest.job.state, 'cancelling')
  assert.deepEqual(store.requestCancel({ jobId: j.jobId, requestId: 'cancel-1' }).event, cancelledRequest.event)
  assert.equal(store.requestCancel({ jobId: j.jobId, requestId: 'cancel-2' }).event, null)
  assert.throws(() => store.transitionJob({ jobId: j.jobId, eventId: 'finished', state: 'cancelled' }), isCode('CONFIRMATION_REQUIRED'))
  assert.equal(store.getJob(j.jobId).state, 'cancelling')
  const done = store.transitionJob({ jobId: j.jobId, eventId: 'finished', state: 'cancelled', confirmation: { source: 'codex', reference: 'upstream-turn-finished' } })
  assert.equal(done.job.state, 'cancelled')
  assert.equal(store.transitionJob({ jobId: j.jobId, eventId: 'finished', state: 'cancelled', confirmation: { source: 'codex', reference: 'upstream-turn-finished' } }).event.sequence, done.event.sequence)
  assert.throws(() => store.transitionJob({ jobId: j.jobId, eventId: 'other', state: 'running' }), isCode('INVALID_TRANSITION'))
  assert.throws(() => store.requestCancel({ jobId: j.jobId, requestId: 'cancel-3' }), isCode('INVALID_TRANSITION'))
  assert.deepEqual(store.listEvents(s.sessionId).map(e => e.data.state), ['queued', 'starting', 'running', 'cancelling', 'cancelled'])
})

test('interrupted jobs reopen as recorded and require explicit uncertain/reconciliation', async t => {
  const path = await temporary(t), store = new NatsumStore(path)
  const s = store.createSession({ requestId: 's', workspace: '/test/workspace', executor: 'codex' })
  const j = store.createJob({ sessionId: s.sessionId, request: request() })
  store.transitionJob({ jobId: j.jobId, eventId: 'start', state: 'starting' })
  store.transitionJob({ jobId: j.jobId, eventId: 'run', state: 'running' })
  store.close()
  const script = `import { NatsumStore } from ${JSON.stringify(new URL('../src/index.mjs', import.meta.url).href)}; const s=new NatsumStore(process.argv[1]); console.log(s.getJob(process.argv[2]).state); s.close()`
  const child = spawnSync(process.execPath, ['--input-type=module', '-e', script, path, j.jobId], { encoding: 'utf8' })
  assert.equal(child.status, 0, child.stderr)
  assert.equal(child.stdout.trim(), 'running')
  const next = new NatsumStore(path)
  assert.equal(next.transitionJob({ jobId: j.jobId, eventId: 'recovery', state: 'uncertain' }).job.state, 'uncertain')
  assert.equal(next.listEvents(s.sessionId).at(-1).data.state, 'uncertain')
  next.close()
})

test('an interrupted uncommitted write does not partially change a job', async t => {
  const path = await temporary(t), store = new NatsumStore(path)
  const s = store.createSession({ requestId: 's', workspace: '/test/workspace', executor: 'codex' })
  const j = store.createJob({ sessionId: s.sessionId, request: request() })
  store.close()
  const script = "import {DatabaseSync} from 'node:sqlite'; const db=new DatabaseSync(process.argv[1]); db.exec('BEGIN IMMEDIATE'); db.prepare(\"UPDATE jobs SET state='completed' WHERE job_id=?\").run(process.argv[2]); process.exit(0)"
  const child = spawnSync(process.execPath, ['--input-type=module', '-e', script, path, j.jobId], { encoding: 'utf8' })
  assert.equal(child.status, 0, child.stderr)
  const recovered = new NatsumStore(path)
  assert.equal(recovered.getJob(j.jobId).state, 'queued')
  assert.deepEqual(recovered.listEvents(s.sessionId).map(event => event.data.state), ['queued'])
  recovered.close()
})

test('a failed event insertion rolls back the associated job transition', async t => {
  const store = new NatsumStore(await temporary(t))
  t.after(() => store.close())
  const s = store.createSession({ requestId: 's', workspace: '/test/workspace', executor: 'codex' })
  const j = store.createJob({ sessionId: s.sessionId, request: request() })
  store.db.exec("CREATE TRIGGER reject_events BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT, 'test failure'); END;")
  assert.throws(() => store.transitionJob({ jobId: j.jobId, eventId: 'start', state: 'starting' }))
  assert.equal(store.getJob(j.jobId).state, 'queued')
  assert.equal(store.listEvents(s.sessionId).length, 1)
  store.db.exec('DROP TRIGGER reject_events')
  assert.equal(store.transitionJob({ jobId: j.jobId, eventId: 'start', state: 'starting' }).event.sequence, 2)
})

test('refuses to reinterpret unrelated or newer databases', async t => {
  const path = await temporary(t)
  const foreign = new DatabaseSync(path)
  foreign.exec('CREATE TABLE unrelated (value TEXT); INSERT INTO unrelated VALUES (\'untouched\');')
  foreign.close()
  assert.throws(() => new NatsumStore(path), isCode('UNSUPPORTED_DATABASE'))
  const check = new DatabaseSync(path)
  assert.equal(check.prepare('SELECT value FROM unrelated').get().value, 'untouched')
  assert.equal(check.prepare('PRAGMA user_version').get().user_version, 0)
  check.close()
  const newerPath = `${path}.newer`, newer = new DatabaseSync(newerPath)
  newer.exec('PRAGMA application_id=1312904275; PRAGMA user_version=2;')
  newer.close()
  assert.throws(() => new NatsumStore(newerPath), isCode('UNSUPPORTED_DATABASE'))
  const verify = new DatabaseSync(newerPath)
  assert.equal(verify.prepare('PRAGMA user_version').get().user_version, 2)
  verify.close()
})

test('concurrent writers share IDs, assign contiguous per-session sequences and deduplicate events', async t => {
  const path = await temporary(t), init = new NatsumStore(path)
  init.close()
  const workers = Array.from({ length: 8 }, (_, number) => new Promise((resolve, reject) => {
    const worker = new Worker(new URL('./concurrent-worker.mjs', import.meta.url), { workerData: { path, number, request: request() } })
    worker.once('message', result => result.error ? reject(new Error(result.error)) : resolve(result))
    worker.once('error', reject)
    worker.once('exit', code => { if (code !== 0) reject(new Error(`worker exit ${code}`)) })
  }))
  const results = await Promise.all(workers)
  assert.equal(new Set(results.map(x => x.sessionId)).size, 1)
  assert.equal(new Set(results.map(x => x.jobId)).size, 1)
  assert.equal(new Set(results.map(x => x.sharedSequence)).size, 1)
  const store = new NatsumStore(path)
  const events = store.listEvents(results[0].sessionId)
  assert.equal(events.length, 82)
  assert.deepEqual(events.map(e => e.sequence), Array.from({ length: 82 }, (_, i) => i + 1))
  assert.equal(events.filter(e => e.eventId === 'same-event').length, 1)
  store.close()
})
