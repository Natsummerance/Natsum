import {usageSnapshot} from "./usage.mjs"
import { createHash } from 'node:crypto'
import { NatsumStore, StoreError } from './index.mjs'

const finalStates = new Set(['completedSuccess', 'completedInterrupted', 'failed'])
const fail = (code, message) => { throw new StoreError(code, message) }
function text(value, field, max = 4096) {
  if (typeof value !== 'string' || !value.trim() || value.length > max) fail('INVALID_INPUT', `${field} must be a nonempty string`)
  return value
}
function canonical(value, ancestors = new Set()) {
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return JSON.stringify(value)
  if (typeof value === 'number' && Number.isFinite(value)) return JSON.stringify(value)
  if (typeof value !== 'object' || ancestors.has(value)) fail('INVALID_INPUT', 'turn must be finite, acyclic JSON')
  if (!Array.isArray(value) && Object.getPrototypeOf(value) !== Object.prototype && Object.getPrototypeOf(value) !== null) fail('INVALID_INPUT', 'turn must contain plain JSON objects')
  ancestors.add(value)
  try {
    if (Array.isArray(value)) {
      for (let i = 0; i < value.length; i++) if (!Object.hasOwn(value, i)) fail('INVALID_INPUT', 'sparse arrays are not JSON')
      return `[${value.map(item => canonical(item, ancestors)).join(',')}]`
    }
    return `{${Object.keys(value).sort().map(key => `${JSON.stringify(key)}:${canonical(value[key], ancestors)}`).join(',')}}`
  } finally { ancestors.delete(value) }
}
function validateTurn(turn) {
  if (!turn || typeof turn !== 'object' || Array.isArray(turn)) fail('INVALID_INPUT', 'turn is required')
  text(turn.id, 'turn.id', 256)
  if (typeof turn.text !== 'string' || !turn.text.trim() || typeof turn.answer !== 'string' || typeof turn.reasoning !== 'string') fail('INVALID_INPUT', 'turn text, answer and reasoning must be strings')
  text(turn.model, 'turn.model')
  if (turn.effort !== undefined) text(turn.effort, 'turn.effort')
  if (!Number.isFinite(turn.started) || !Number.isFinite(turn.ended) || turn.ended < turn.started) fail('INVALID_INPUT', 'turn needs valid start and end timestamps')
  if (turn.firstToken !== undefined && (!Number.isFinite(turn.firstToken) || turn.firstToken < turn.started || turn.firstToken > turn.ended)) fail('INVALID_INPUT', 'invalid first token timestamp')
  if (!finalStates.has(turn.state)) fail('INVALID_INPUT', 'only finished turns may be stored')
  if (turn.state === 'completedSuccess' && !turn.answer.trim()) fail('INVALID_INPUT', 'successful turn must have an answer')
  return canonical(turn)
}
function page(limit = 100, offset = 0) {
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 1000 || !Number.isSafeInteger(offset) || offset < 0) fail('INVALID_INPUT', 'invalid pagination')
  return [limit, offset]
}

/** Same SQLite database and transaction owner as NatsumStore; no execution or network. */
export class ConversationHistory {
  constructor(path) {
    this.store = new NatsumStore(path)
    try {
      this.store.db.exec(`CREATE TABLE IF NOT EXISTS history_sessions (
        workspace TEXT NOT NULL, session_id TEXT NOT NULL, title TEXT NOT NULL,
        created_at REAL NOT NULL, updated_at REAL NOT NULL, turn_count INTEGER NOT NULL,
        PRIMARY KEY (workspace, session_id)
      );
      CREATE TABLE IF NOT EXISTS session_presets (workspace TEXT NOT NULL, session_id TEXT NOT NULL, preset TEXT NOT NULL, PRIMARY KEY(workspace,session_id));
      CREATE TABLE IF NOT EXISTS disabled_session_teams (
        workspace TEXT NOT NULL, session_id TEXT NOT NULL, PRIMARY KEY (workspace,session_id)
      );
      CREATE TABLE IF NOT EXISTS workspace_preferences (
        workspace TEXT PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS history_turns (
        workspace TEXT NOT NULL, session_id TEXT NOT NULL, turn_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL, digest TEXT NOT NULL, turn_json TEXT NOT NULL,
        PRIMARY KEY (workspace, session_id, turn_id), UNIQUE(workspace, session_id, ordinal),
        FOREIGN KEY(workspace, session_id) REFERENCES history_sessions(workspace, session_id)
      );`)
    } catch (error) { this.store.close(); throw error }
  }
  preferences({ workspace, patch, expectedRevision }) {
    text(workspace, 'workspace')
    return this.store.transaction(() => {
      const db = this.store.db
      const row = db.prepare('SELECT revision,body FROM workspace_preferences WHERE workspace=?').get(workspace)
      const prior = row ? { revision: row.revision, values: JSON.parse(row.body) } : { revision: 0, values: {} }
      if (patch === undefined) return prior
      if (!patch || typeof patch !== 'object' || Array.isArray(patch)) fail('INVALID_INPUT', 'expected preference object')
      if (expectedRevision !== prior.revision) fail('REVISION_CONFLICT', 'settings changed in another window')
      const values = { ...prior.values, ...patch }
      const body = canonical(values)
      if (Buffer.byteLength(body) > 512 * 1024) fail('TOO_LARGE', 'preferences too large')
      db.prepare('INSERT OR REPLACE INTO workspace_preferences VALUES (?,?,?)').run(workspace, prior.revision + 1, body)
      return { revision: prior.revision + 1, values }
    })
  }
  appUsage(params) {return usageSnapshot(this.store.db,params)}
  usage({workspace}) {
    text(workspace,'workspace')
    return this.store.db.prepare("SELECT session_id, turn_id, json_extract(turn_json,'$.model') AS model, json_extract(turn_json,'$.started') AS started, json_extract(turn_json,'$.ended') AS ended, json_extract(turn_json,'$.state') AS state, json_extract(turn_json,'$.usage') AS usage, json_extract(turn_json,'$.tools') AS tools FROM history_turns WHERE workspace=? ORDER BY ordinal").all(workspace).map(row=>({...row,usage:row.usage?JSON.parse(row.usage):{},tools:row.tools?JSON.parse(row.tools):[]}))
  }
  sessionPreset({workspace,sessionId,value}) {
    text(workspace,'workspace'); text(sessionId,'sessionId',100)
    const db=this.store.db
    if (value === undefined) return db.prepare('SELECT preset FROM session_presets WHERE workspace=? AND session_id=?').get(workspace,sessionId)?.preset ?? 'standard'
    if (!['standard','ptc','minimal','cordis'].includes(value)) fail('INVALID_INPUT','invalid session preset')
    db.prepare('INSERT OR REPLACE INTO session_presets VALUES (?,?,?)').run(workspace,sessionId,value)
    return value
  }
  sessionTeam({workspace,sessionId,enabled}) {
    text(workspace,'workspace'); text(sessionId,'sessionId',100)
    const db=this.store.db
    if (enabled === undefined) return !db.prepare('SELECT 1 FROM disabled_session_teams WHERE workspace=? AND session_id=?').get(workspace,sessionId)
    if (typeof enabled !== 'boolean') fail('INVALID_INPUT','team selection must be a boolean')
    if (enabled) db.prepare('DELETE FROM disabled_session_teams WHERE workspace=? AND session_id=?').run(workspace,sessionId)
    else db.prepare('INSERT OR IGNORE INTO disabled_session_teams VALUES (?,?)').run(workspace,sessionId)
    return enabled
  }
  close() { this.store.close() }
  purge({workspace,sessionId,expectedTurnCount,expectedUpdatedAt}) {
    text(workspace,'workspace');text(sessionId,'sessionId',256)
    return this.store.transaction(()=>{
      const db=this.store.db,row=db.prepare('SELECT turn_count,updated_at FROM history_sessions WHERE workspace=? AND session_id=?').get(workspace,sessionId)
      if(!row)return {deleted:true}
      if(row.turn_count!==expectedTurnCount || row.updated_at!==expectedUpdatedAt)fail('REVISION_CONFLICT','conversation changed since deletion preview')
      for(const table of ['history_turns','session_presets','disabled_session_teams','history_sessions'])db.prepare(`DELETE FROM ${table} WHERE workspace=? AND session_id=?`).run(workspace,sessionId)
      return {deleted:true}
    })
  }
  append({ workspace, sessionId, turn, expectedTurnCount }) {
    text(workspace, 'workspace'); text(sessionId, 'sessionId', 256)
    if (!Number.isSafeInteger(expectedTurnCount) || expectedTurnCount < 0) fail('INVALID_INPUT', 'expectedTurnCount is required')
    const json = validateTurn(turn), digest = createHash('sha256').update(json).digest('hex')
    if (Buffer.byteLength(json) > 24 * 1024 * 1024) fail('TOO_LARGE', 'turn exceeds 24 MiB')
    return this.store.transaction(() => {
      const db = this.store.db
      const existing = db.prepare('SELECT digest FROM history_turns WHERE workspace=? AND session_id=? AND turn_id=?').get(workspace, sessionId, turn.id)
      const session = db.prepare('SELECT * FROM history_sessions WHERE workspace=? AND session_id=?').get(workspace, sessionId)
      if (existing) {
        if (existing.digest !== digest) fail('IDEMPOTENCY_CONFLICT', 'turn id already exists with different content')
        return { id: sessionId, turnCount: session.turn_count, appended: false }
      }
      const count = session?.turn_count ?? 0
      if (count !== expectedTurnCount) fail('REVISION_CONFLICT', 'session turn count has changed')
      if (!session) db.prepare('INSERT INTO history_sessions VALUES (?,?,?,?,?,?)').run(workspace, sessionId, turn.text.slice(0, 80), turn.started, turn.ended, 0)
      db.prepare('INSERT INTO history_turns VALUES (?,?,?,?,?,?)').run(workspace, sessionId, turn.id, count + 1, digest, json)
      db.prepare('UPDATE history_sessions SET turn_count=?, updated_at=? WHERE workspace=? AND session_id=?')
        .run(count + 1, Math.max(session?.updated_at ?? turn.ended, turn.ended), workspace, sessionId)
      return { id: sessionId, turnCount: count + 1, appended: true }
    })
  }
  list({ workspace, limit, offset }) {
    text(workspace, 'workspace'); const [take, skip] = page(limit, offset)
    const sessions = this.store.db.prepare('SELECT session_id,title,created_at,updated_at,turn_count FROM history_sessions WHERE workspace=? ORDER BY updated_at DESC,session_id LIMIT ? OFFSET ?')
      .all(workspace, take, skip).map(row => ({ id: row.session_id, title: row.title, createdAt: row.created_at, updatedAt: row.updated_at, turnCount: row.turn_count }))
    return { sessions }
  }
  /** Search only this authorized workspace's stored user and assistant text. */
  search({ workspace, query = '', limit, offset }) {
    text(workspace, 'workspace')
    if (typeof query !== 'string' || query.length > 512) fail('INVALID_INPUT', 'invalid search query')
    const needle = query.trim().toLocaleLowerCase(), [take, skip] = page(limit, offset)
    const rows = this.store.db.prepare(`SELECT s.session_id,s.title,s.created_at,s.updated_at,s.turn_count,t.turn_json
      FROM history_sessions s LEFT JOIN history_turns t ON s.workspace=t.workspace AND s.session_id=t.session_id
      WHERE s.workspace=? ORDER BY s.updated_at DESC,s.session_id,t.ordinal`).iterate(workspace)
    const found = []
    let current
    const commit = () => {
      if (!current || (needle && !current.matched)) return
      delete current.matched
      if (current.searchSnippets.length) current.searchSnippet = current.searchSnippets[0]
      else delete current.searchSnippets
      found.push(current)
    }
    for (const row of rows) {
      if (!current || current.id !== row.session_id) {
        commit()
        current = { id: row.session_id, title: row.title, createdAt: row.created_at, updatedAt: row.updated_at,
          turnCount: row.turn_count, matched: !needle || row.title.toLocaleLowerCase().includes(needle), searchSnippets: [] }
      }
      if (!needle || !row.turn_json) continue
      const turn = JSON.parse(row.turn_json)
      for (const body of [turn.text, turn.answer]) {
        if (typeof body !== 'string') continue
        const normalized = body.toLocaleLowerCase()
        let from = 0
        while (from < normalized.length) {
          const index = normalized.indexOf(needle, from)
          if (index < 0) break
          current.matched = true
          if (current.searchSnippets.length < 4) {
            const start = Math.max(0, index - 45), end = Math.min(body.length, index + needle.length + 75)
            const snippet = `${start ? '...' : ''}${body.slice(start, end).replace(/\s+/g, ' ').trim()}${end < body.length ? '...' : ''}`
            if (snippet && !current.searchSnippets.includes(snippet)) current.searchSnippets.push(snippet)
          }
          from = index + Math.max(needle.length, 1)
          if (current.searchSnippets.length >= 4) break
        }
      }
    }
    commit()
    return { sessions: found.slice(skip, skip + take), total: found.length, hasMore: skip + take < found.length }
  }
  load({ workspace, sessionId }) {
    text(workspace, 'workspace'); text(sessionId, 'sessionId', 256)
    const db = this.store.db
    if (!db.prepare('SELECT 1 FROM history_sessions WHERE workspace=? AND session_id=?').get(workspace, sessionId)) fail('NOT_FOUND', 'session not found in workspace')
    const turns = db.prepare('SELECT turn_json FROM history_turns WHERE workspace=? AND session_id=? ORDER BY ordinal').all(workspace, sessionId).map(row => JSON.parse(row.turn_json))
    return { id: sessionId, turns }
  }
}
