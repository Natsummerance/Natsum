import { randomUUID, createHash } from 'node:crypto'
import { DatabaseSync } from 'node:sqlite'

const executors = new Set(['zcode', 'dsh', 'codex', 'opencode', 'pi', 'claude', 'loop', 'natsum'])
const kinds = new Set(['text', 'reasoning', 'tool', 'approval', 'usage', 'error', 'gap'])
const durabilities = new Set(['transient', 'committed', 'unknown'])
const terminal = new Set(['completed', 'failed', 'cancelled'])
const transitions = {
  queued: new Set(['starting', 'cancelling', 'failed', 'uncertain']),
  starting: new Set(['running', 'cancelling', 'completed', 'failed', 'uncertain']),
  running: new Set(['waiting_approval', 'cancelling', 'completed', 'failed', 'uncertain']),
  waiting_approval: new Set(['running', 'cancelling', 'completed', 'failed', 'uncertain']),
  cancelling: new Set(['cancelled', 'completed', 'failed', 'uncertain']),
  uncertain: new Set(['running', 'cancelling', 'completed', 'failed', 'cancelled']),
  completed: new Set(), failed: new Set(), cancelled: new Set(),
}

export class StoreError extends Error {
  constructor(code, message) { super(message); this.name = 'StoreError'; this.code = code }
}

function required(value, label) {
  if (typeof value !== 'string' || value.trim() === '' || value.length > 4096) {
    throw new StoreError('INVALID_INPUT', `${label} must be a nonempty string of at most 4096 characters`)
  }
  return value
}

// Reject values whose JSON representation would silently change or lose information.
function canonical(value, ancestors = new Set()) {
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return JSON.stringify(value)
  if (typeof value === 'number' && Number.isFinite(value)) return JSON.stringify(value)
  if (typeof value !== 'object' || ancestors.has(value)) throw new StoreError('INVALID_INPUT', 'value must be finite, acyclic JSON')
  if (!Array.isArray(value) && Object.getPrototypeOf(value) !== Object.prototype && Object.getPrototypeOf(value) !== null) {
    throw new StoreError('INVALID_INPUT', 'value must contain plain JSON objects')
  }
  ancestors.add(value)
  try {
    if (Array.isArray(value)) {
      for (let index = 0; index < value.length; index++) if (!Object.hasOwn(value, index)) throw new StoreError('INVALID_INPUT', 'sparse arrays are not JSON')
      return `[${value.map(item => canonical(item, ancestors)).join(',')}]`
    }
    return `{${Object.keys(value).sort().map(key => `${JSON.stringify(key)}:${canonical(value[key], ancestors)}`).join(',')}}`
  } finally { ancestors.delete(value) }
}
const fingerprint = value => createHash('sha256').update(canonical(value)).digest('hex')
const now = () => new Date().toISOString()
const id = prefix => `${prefix}_${randomUUID()}`
function pagination(limit, offset) {
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 10000 || !Number.isSafeInteger(offset) || offset < 0) throw new StoreError('INVALID_INPUT', 'invalid pagination')
}
const sessionFromRow = r => ({ sessionId: r.session_id, workspace: r.workspace, executor: r.executor, createdAt: r.created_at })
const jobFromRow = r => ({ jobId: r.job_id, sessionId: r.session_id, request: JSON.parse(r.request_json), state: r.state, createdAt: r.created_at, updatedAt: r.updated_at })

function validExecutor(executor) {
  if (!executors.has(executor)) throw new StoreError('INVALID_INPUT', 'unknown executor')
}
function taskRequest(request) {
  if (!request || typeof request !== 'object') throw new StoreError('INVALID_INPUT', 'request is required')
  required(request.requestId, 'requestId'); required(request.workspace, 'workspace'); required(request.task, 'task')
  if (!request.model || typeof request.model !== 'object') throw new StoreError('INVALID_INPUT', 'model is required')
  required(request.model.id, 'model.id'); required(request.model.provider, 'model.provider')
  if (request.model.effort !== undefined) required(request.model.effort, 'model.effort')
  if (request.executor !== undefined) validExecutor(request.executor)
  for (const field of ['requiredCapabilities', 'allowedActions']) {
    if (!Array.isArray(request[field]) || request[field].some(x => typeof x !== 'string' || !x.trim())) throw new StoreError('INVALID_INPUT', `${field} must be an array of nonempty strings`)
  }
  if (typeof request.allowRemote !== 'boolean') throw new StoreError('INVALID_INPUT', 'allowRemote must be boolean')
  canonical(request)
}

export class NatsumStore {
  constructor(path) {
    required(path, 'database path')
    this.db = new DatabaseSync(path)
    try {
      this.db.exec('PRAGMA busy_timeout=10000; PRAGMA foreign_keys=ON;')
      const version = this.db.prepare('PRAGMA user_version').get().user_version
      const appId = this.db.prepare('PRAGMA application_id').get().application_id
      const existingObjects = this.db.prepare("SELECT COUNT(*) AS count FROM sqlite_master WHERE type IN ('table','view','trigger') AND name NOT LIKE 'sqlite_%'").get().count
      const empty = version === 0 && appId === 0 && existingObjects === 0
      const recognized = version === 1 && appId === 1312904275
      if (!empty && !recognized) throw new StoreError('UNSUPPORTED_DATABASE', 'database is not an empty or recognized Natsum v1 store')
      this.db.exec(`PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS sessions (
          session_id TEXT PRIMARY KEY, workspace TEXT NOT NULL, executor TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS jobs (
          job_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(session_id),
          request_json TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          UNIQUE(job_id, session_id)
        );
        CREATE TABLE IF NOT EXISTS requests (
          request_id TEXT PRIMARY KEY, operation TEXT NOT NULL, fingerprint TEXT NOT NULL,
          target_id TEXT NOT NULL, event_id TEXT
        );
        CREATE TABLE IF NOT EXISTS events (
          event_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, session_id TEXT NOT NULL,
          sequence INTEGER NOT NULL CHECK(sequence > 0), fingerprint TEXT NOT NULL, event_json TEXT NOT NULL,
          UNIQUE(session_id, sequence), FOREIGN KEY(job_id, session_id) REFERENCES jobs(job_id, session_id)
        );
        CREATE INDEX IF NOT EXISTS jobs_by_session ON jobs(session_id, created_at, job_id);
        PRAGMA application_id=1312904275; PRAGMA user_version=1; COMMIT;`)
    } catch (error) { try { this.db.exec('ROLLBACK') } catch {} this.db.close(); throw error }
  }

  close() { this.db.close() }
  transaction(work) {
    // 运行终态、历史与最终事件需要同一事务；内部仓储方法用 savepoint 保留原子性。
    const depth = this.transactionDepth ?? 0, savepoint = `natsum_nested_${depth}`
    this.db.exec(depth ? `SAVEPOINT ${savepoint}` : 'BEGIN IMMEDIATE')
    this.transactionDepth = depth + 1
    try { const result = work(); this.db.exec(depth ? `RELEASE ${savepoint}` : 'COMMIT'); return result }
    catch (error) { try { this.db.exec(depth ? `ROLLBACK TO ${savepoint}; RELEASE ${savepoint}` : 'ROLLBACK') } catch {} throw error }
    finally { this.transactionDepth = depth }
  }
  lookupRequest(requestId, operation, digest) {
    const row = this.db.prepare('SELECT * FROM requests WHERE request_id=?').get(requestId)
    if (row && (row.operation !== operation || row.fingerprint !== digest)) throw new StoreError('IDEMPOTENCY_CONFLICT', 'requestId is already bound to a different request')
    return row
  }
  rememberRequest(requestId, operation, digest, targetId, eventId = null) {
    this.db.prepare('INSERT INTO requests VALUES (?,?,?,?,?)').run(requestId, operation, digest, targetId, eventId)
  }
  getSession(sessionId) {
    required(sessionId, 'sessionId')
    const r = this.db.prepare('SELECT * FROM sessions WHERE session_id=?').get(sessionId)
    if (!r) throw new StoreError('NOT_FOUND', 'session not found')
    return sessionFromRow(r)
  }
  listSessions({ workspace, limit = 100, offset = 0 } = {}) {
    pagination(limit, offset)
    if (workspace !== undefined) required(workspace, 'workspace')
    const rows = workspace === undefined
      ? this.db.prepare('SELECT * FROM sessions ORDER BY created_at,session_id LIMIT ? OFFSET ?').all(limit, offset)
      : this.db.prepare('SELECT * FROM sessions WHERE workspace=? ORDER BY created_at,session_id LIMIT ? OFFSET ?').all(workspace, limit, offset)
    return rows.map(sessionFromRow)
  }
  getJob(jobId) {
    required(jobId, 'jobId')
    const r = this.db.prepare('SELECT * FROM jobs WHERE job_id=?').get(jobId)
    if (!r) throw new StoreError('NOT_FOUND', 'job not found')
    return jobFromRow(r)
  }
  listJobs(sessionId, { limit = 100, offset = 0 } = {}) {
    this.getSession(sessionId); pagination(limit, offset)
    return this.db.prepare('SELECT * FROM jobs WHERE session_id=? ORDER BY created_at,job_id LIMIT ? OFFSET ?').all(sessionId, limit, offset).map(jobFromRow)
  }
  getEvent(eventId) {
    const r = this.db.prepare('SELECT event_json FROM events WHERE event_id=?').get(required(eventId, 'eventId'))
    if (!r) throw new StoreError('NOT_FOUND', 'event not found')
    return JSON.parse(r.event_json)
  }
  createSession({ requestId, workspace, executor }) {
    required(requestId, 'requestId'); required(workspace, 'workspace'); validExecutor(executor)
    const digest = fingerprint({ workspace, executor })
    return this.transaction(() => {
      const prior = this.lookupRequest(requestId, 'createSession', digest)
      if (prior) return this.getSession(prior.target_id)
      const sessionId = id('ses')
      this.db.prepare('INSERT INTO sessions VALUES (?,?,?,?)').run(sessionId, workspace, executor, now())
      this.rememberRequest(requestId, 'createSession', digest, sessionId)
      return this.getSession(sessionId)
    })
  }
  createJob({ sessionId, request }) {
    required(sessionId, 'sessionId'); taskRequest(request)
    const digest = fingerprint({ sessionId, request })
    return this.transaction(() => {
      const prior = this.lookupRequest(request.requestId, 'createJob', digest)
      if (prior) return this.getJob(prior.target_id)
      const session = this.getSession(sessionId)
      if (request.workspace !== session.workspace || (request.executor !== undefined && request.executor !== session.executor)) {
        throw new StoreError('SESSION_CONFLICT', 'request workspace or executor differs from session')
      }
      const jobId = id('job'), timestamp = now()
      this.db.prepare('INSERT INTO jobs VALUES (?,?,?,?,?,?)').run(jobId, sessionId, canonical(request), 'queued', timestamp, timestamp)
      const event = this.writeEvent({ eventId: id('evt'), jobId, sessionId, occurredAt: timestamp, executor: 'natsum', kind: 'state', durability: 'committed', data: { from: null, state: 'queued' } }, fingerprint({ type: 'job-created', jobId }))
      this.rememberRequest(request.requestId, 'createJob', digest, jobId, event.eventId)
      return this.getJob(jobId)
    })
  }
  writeEvent(input, digest) {
    const sequence = this.db.prepare('SELECT COALESCE(MAX(sequence),0)+1 AS next FROM events WHERE session_id=?').get(input.sessionId).next
    const event = { schemaVersion: 1, ...input, sequence }
    this.db.prepare('INSERT INTO events VALUES (?,?,?,?,?,?)').run(input.eventId, input.jobId, input.sessionId, sequence, digest, canonical(event))
    return event
  }
  existingEvent(eventId, digest) {
    const existing = this.db.prepare('SELECT fingerprint,event_json FROM events WHERE event_id=?').get(eventId)
    if (existing && existing.fingerprint !== digest) throw new StoreError('IDEMPOTENCY_CONFLICT', 'eventId is already bound to different event data')
    return existing ? JSON.parse(existing.event_json) : null
  }
  appendEvent(input) {
    required(input?.eventId, 'eventId'); required(input.jobId, 'jobId'); required(input.sessionId, 'sessionId')
    required(input.occurredAt, 'occurredAt')
    if (!Number.isFinite(Date.parse(input.occurredAt))) throw new StoreError('INVALID_INPUT', 'occurredAt must be a date')
    validExecutor(input.executor)
    if (!kinds.has(input.kind) || !durabilities.has(input.durability) || !Object.hasOwn(input, 'data')) throw new StoreError('INVALID_INPUT', 'invalid event kind, durability or data')
    for (const key of ['nativeSessionId', 'nativeTurnId', 'rawRef']) if (input[key] !== undefined) required(input[key], key)
    const allowed = new Set(['eventId', 'jobId', 'sessionId', 'occurredAt', 'executor', 'kind', 'durability', 'data', 'nativeSessionId', 'nativeTurnId', 'rawRef'])
    if (Object.keys(input).some(key => !allowed.has(key))) throw new StoreError('INVALID_INPUT', 'unknown event field')
    const digest = fingerprint({ type: 'event', input })
    return this.transaction(() => {
      const prior = this.existingEvent(input.eventId, digest)
      if (prior) return prior
      const job = this.getJob(input.jobId), session = this.getSession(input.sessionId)
      if (job.sessionId !== input.sessionId || (input.executor !== 'natsum' && input.executor !== session.executor)) throw new StoreError('SESSION_CONFLICT', 'event does not belong to session or executor')
      return this.writeEvent(input, digest)
    })
  }
  listEvents(sessionId, { after = 0, limit = 1000 } = {}) {
    this.getSession(sessionId)
    if (!Number.isSafeInteger(after) || after < 0 || !Number.isSafeInteger(limit) || limit < 1 || limit > 10000) throw new StoreError('INVALID_INPUT', 'invalid event pagination')
    return this.db.prepare('SELECT event_json FROM events WHERE session_id=? AND sequence>? ORDER BY sequence LIMIT ?').all(sessionId, after, limit).map(row => JSON.parse(row.event_json))
  }
  transitionJob({ jobId, eventId, state, confirmation }) {
    required(jobId, 'jobId'); required(eventId, 'eventId')
    if (!Object.hasOwn(transitions, state)) throw new StoreError('INVALID_INPUT', 'unknown state')
    if (state === 'cancelled') {
      if (!confirmation || typeof confirmation !== 'object') throw new StoreError('CONFIRMATION_REQUIRED', 'cancelled requires executor confirmation')
      required(confirmation.source, 'confirmation.source'); required(confirmation.reference, 'confirmation.reference')
    }
    const digest = fingerprint({ type: 'transition', jobId, state, ...(confirmation === undefined ? {} : { confirmation }) })
    return this.transaction(() => {
      const prior = this.existingEvent(eventId, digest)
      if (prior) return { job: this.getJob(jobId), event: prior }
      const job = this.getJob(jobId)
      if (!transitions[job.state].has(state)) throw new StoreError('INVALID_TRANSITION', `${job.state} cannot transition to ${state}`)
      const timestamp = now()
      this.db.prepare('UPDATE jobs SET state=?,updated_at=? WHERE job_id=?').run(state, timestamp, jobId)
      const data = { from: job.state, state, ...(confirmation === undefined ? {} : { confirmation }) }
      const event = this.writeEvent({ eventId, jobId, sessionId: job.sessionId, occurredAt: timestamp, executor: 'natsum', kind: 'state', durability: 'committed', data }, digest)
      return { job: this.getJob(jobId), event }
    })
  }
  requestCancel({ jobId, requestId }) {
    required(jobId, 'jobId'); required(requestId, 'requestId')
    const digest = fingerprint({ jobId })
    return this.transaction(() => {
      const prior = this.lookupRequest(requestId, 'cancel', digest)
      if (prior) return { job: this.getJob(jobId), event: prior.event_id ? this.getEvent(prior.event_id) : null }
      const job = this.getJob(jobId)
      if (terminal.has(job.state)) throw new StoreError('INVALID_TRANSITION', 'terminal job cannot be cancelled')
      let event = null
      if (job.state !== 'cancelling') {
        if (!transitions[job.state].has('cancelling')) throw new StoreError('INVALID_TRANSITION', 'job cannot enter cancelling')
        const timestamp = now(), eventId = id('evt')
        this.db.prepare('UPDATE jobs SET state=?,updated_at=? WHERE job_id=?').run('cancelling', timestamp, jobId)
        event = this.writeEvent({ eventId, jobId, sessionId: job.sessionId, occurredAt: timestamp, executor: 'natsum', kind: 'state', durability: 'committed', data: { from: job.state, state: 'cancelling' } }, fingerprint({ type: 'cancel', requestId, jobId }))
      }
      this.rememberRequest(requestId, 'cancel', digest, jobId, event?.eventId ?? null)
      return { job: this.getJob(jobId), event }
    })
  }
}
