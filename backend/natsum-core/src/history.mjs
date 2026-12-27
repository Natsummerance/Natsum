import {usageSnapshot,usageStatsSnapshot} from "./usage.mjs"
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
function validateTurn(turn, nativeCompleted = false) {
  if (!turn || typeof turn !== 'object' || Array.isArray(turn)) fail('INVALID_INPUT', 'turn is required')
  text(turn.id, 'turn.id', 256)
  if (typeof turn.text !== 'string' || !turn.text.trim() || typeof turn.answer !== 'string' || typeof turn.reasoning !== 'string') fail('INVALID_INPUT', 'turn text, answer and reasoning must be strings')
  text(turn.model, 'turn.model')
  if (turn.effort !== undefined) text(turn.effort, 'turn.effort')
  if (!Number.isFinite(turn.started) || !Number.isFinite(turn.ended) || turn.ended < turn.started) fail('INVALID_INPUT', 'turn needs valid start and end timestamps')
  if (turn.firstToken !== undefined && (!Number.isFinite(turn.firstToken) || turn.firstToken < turn.started || turn.firstToken > turn.ended)) fail('INVALID_INPUT', 'invalid first token timestamp')
  if (!finalStates.has(turn.state)) fail('INVALID_INPUT', 'only finished turns may be stored')
  const completedTool=Array.isArray(turn.tools)&&turn.tools.some(tool=>tool&&typeof tool.id==='string'&&typeof tool.name==='string'&&['succeeded','failed','cancelled'].includes(tool.state))
  // 原生命令/工具轮次可以没有助手正文。只有真实工具结果，或持久运行
  // owner已经收到终止确认时才接受，不能为满足旧校验补一段虚构回答。
  if (turn.state === 'completedSuccess' && !turn.answer.trim() && !completedTool && !nativeCompleted) fail('INVALID_INPUT', 'successful turn must have an answer or a confirmed native outcome')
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
      CREATE TABLE IF NOT EXISTS native_preset_locks (workspace TEXT NOT NULL, session_id TEXT NOT NULL, preset TEXT NOT NULL, PRIMARY KEY(workspace,session_id));
      CREATE TABLE IF NOT EXISTS session_titles (workspace TEXT NOT NULL, session_id TEXT NOT NULL, title TEXT NOT NULL, source TEXT NOT NULL, PRIMARY KEY(workspace,session_id));
      CREATE TABLE IF NOT EXISTS disabled_session_teams (
        workspace TEXT NOT NULL, session_id TEXT NOT NULL, PRIMARY KEY (workspace,session_id)
      );
      CREATE TABLE IF NOT EXISTS workspace_preferences (
        workspace TEXT PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS purged_gui_sessions (
        workspace TEXT NOT NULL, session_id TEXT NOT NULL, deleted_at REAL NOT NULL,
        PRIMARY KEY (workspace, session_id)
      );
      CREATE TABLE IF NOT EXISTS session_objectives (
        workspace TEXT NOT NULL, session_id TEXT NOT NULL, state TEXT NOT NULL,
        PRIMARY KEY (workspace, session_id)
      );
      CREATE TABLE IF NOT EXISTS session_mode_revisions (
        workspace TEXT NOT NULL, session_id TEXT NOT NULL, revision INTEGER NOT NULL,
        PRIMARY KEY (workspace, session_id)
      );
      CREATE TABLE IF NOT EXISTS session_permissions (
        workspace TEXT NOT NULL, session_id TEXT NOT NULL, permission TEXT NOT NULL,
        PRIMARY KEY (workspace, session_id)
      );
      CREATE TABLE IF NOT EXISTS history_turns (
        workspace TEXT NOT NULL, session_id TEXT NOT NULL, turn_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL, digest TEXT NOT NULL, turn_json TEXT NOT NULL,
        PRIMARY KEY (workspace, session_id, turn_id), UNIQUE(workspace, session_id, ordinal),
        FOREIGN KEY(workspace, session_id) REFERENCES history_sessions(workspace, session_id)
      );`)
    } catch (error) { this.store.close(); throw error }
  }
  preferences({ workspace, patch, expectedRevision, clearFields = [] }) {
    text(workspace, 'workspace')
    return this.store.transaction(() => {
      const db = this.store.db
      const row = db.prepare('SELECT revision,body FROM workspace_preferences WHERE workspace=?').get(workspace)
      const prior = row ? { revision: row.revision, values: JSON.parse(row.body) } : { revision: 0, values: {} }
      if (patch === undefined) return prior
      if (!patch || typeof patch !== 'object' || Array.isArray(patch)) fail('INVALID_INPUT', 'expected preference object')
      if (!Array.isArray(clearFields) || clearFields.length > 64 || clearFields.some(key => typeof key !== 'string' || !key.startsWith('gloom.') || Object.hasOwn(patch, key)) || new Set(clearFields).size !== clearFields.length) fail('INVALID_INPUT', 'invalid preference reset')
      if (expectedRevision !== prior.revision) fail('REVISION_CONFLICT', 'settings changed in another window')
      const values = { ...prior.values, ...patch }
      for (const key of clearFields) delete values[key]
      const body = canonical(values)
      if (Buffer.byteLength(body) > 512 * 1024) fail('TOO_LARGE', 'preferences too large')
      db.prepare('INSERT OR REPLACE INTO workspace_preferences VALUES (?,?,?)').run(workspace, prior.revision + 1, body)
      return { revision: prior.revision + 1, values }
    })
  }
  appUsage(params) {return usageSnapshot(this.store.db,params)}
  usageStats(params) {return usageStatsSnapshot(this.store.db,params)}
  usage({workspace}) {
    text(workspace,'workspace')
    return this.store.db.prepare("SELECT session_id, turn_id, json_extract(turn_json,'$.model') AS model, json_extract(turn_json,'$.started') AS started, json_extract(turn_json,'$.ended') AS ended, json_extract(turn_json,'$.state') AS state, json_extract(turn_json,'$.usage') AS usage, json_extract(turn_json,'$.tools') AS tools FROM history_turns WHERE workspace=? ORDER BY ordinal").all(workspace).map(row=>({...row,usage:row.usage?JSON.parse(row.usage):{},tools:row.tools?JSON.parse(row.tools):[]}))
  }
  sessionPreset({workspace,sessionId,value}) {
    text(workspace,'workspace'); text(sessionId,'sessionId',100)
    const db=this.store.db
    if (value === undefined) return db.prepare('SELECT preset FROM session_presets WHERE workspace=? AND session_id=?').get(workspace,sessionId)?.preset ?? 'standard'
    if (!['standard','ptc','minimal','cordis'].includes(value)) fail('INVALID_INPUT','invalid session preset')
    const locked=this.sessionPresetLock({workspace,sessionId})
    if(locked!==null&&locked!==value)fail('PRESET_LOCK_CONFLICT','native DSH session has already started; start a new conversation to change its preset')
    db.prepare('INSERT OR REPLACE INTO session_presets VALUES (?,?,?)').run(workspace,sessionId,value)
    return value
  }
  sessionPresetLock({workspace,sessionId,value}) {
    text(workspace,'workspace');text(sessionId,'sessionId',100)
    const db=this.store.db
    const read=()=>db.prepare('SELECT preset FROM native_preset_locks WHERE workspace=? AND session_id=?').get(workspace,sessionId)?.preset??null
    if(value===undefined)return read()
    return this.store.transaction(()=>{
      const prior=read()
      if(!['standard','ptc','minimal','cordis'].includes(value))fail('INVALID_INPUT','invalid native preset')
      if(prior!==null&&prior!==value)fail('PRESET_LOCK_CONFLICT','native session preset is locked')
      const selected=db.prepare('SELECT preset FROM session_presets WHERE workspace=? AND session_id=?').get(workspace,sessionId)
      if (prior===null && selected && selected.preset!==value) return null
      db.prepare('INSERT OR IGNORE INTO native_preset_locks VALUES (?,?,?)').run(workspace,sessionId,value)
      db.prepare('INSERT OR REPLACE INTO session_presets VALUES (?,?,?)').run(workspace,sessionId,value)
      return value
    })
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
  sessionObjectives({workspace,sessionId,value}) {
    text(workspace,'workspace'); text(sessionId,'sessionId',100)
    const db=this.store.db
    if (value===undefined) {
      const row=db.prepare('SELECT state FROM session_objectives WHERE workspace=? AND session_id=?').get(workspace,sessionId)
      return row?JSON.parse(row.state):null
    }
    if(!value.goal && !value.plan.active) db.prepare('DELETE FROM session_objectives WHERE workspace=? AND session_id=?').run(workspace,sessionId)
    else db.prepare('INSERT OR REPLACE INTO session_objectives VALUES (?,?,?)').run(workspace,sessionId,JSON.stringify(value))
    return value
  }
  // 旧库的版本只跟随计划或目标，清空最后一个目标时会回到 0。用独立版本
  // 保护权限、预设和计划，避免冷启动后接纳旧窗口的授权。一次查询取得同一快照。
  sessionModeState({workspace,sessionId}) {
    text(workspace,'workspace'); text(sessionId,'sessionId',100)
    const row=this.store.db.prepare(`
      SELECT o.state, r.revision, p.permission, l.preset AS presetLock, s.preset,
             t.session_id IS NULL AS teamEnabled, h.session_id IS NOT NULL AS hasHistory
      FROM (SELECT ? AS workspace, ? AS session_id)
      LEFT JOIN session_objectives o USING (workspace,session_id)
      LEFT JOIN session_mode_revisions r USING (workspace,session_id)
      LEFT JOIN session_permissions p USING (workspace,session_id)
      LEFT JOIN native_preset_locks l USING (workspace,session_id)
      LEFT JOIN session_presets s USING (workspace,session_id)
      LEFT JOIN history_sessions h USING (workspace,session_id)
      LEFT JOIN disabled_session_teams t USING (workspace,session_id)`).get(workspace,sessionId)
    const objective = row.state ? JSON.parse(row.state) : null
    return {objective, revision:row.revision ?? objective?.revision ?? 0, permission:row.permission ?? (row.hasHistory ? 'read-only' : null),
            presetLock:row.presetLock, preset:row.preset ?? 'standard', teamEnabled:!!row.teamEnabled}
  }
  // A menu lookup does not create a grant. Freeze a new session's initial
  // permission on admission, without manufacturing a UI revision change.
  bindSessionPermission({workspace,sessionId,revision,permission}) {
    return this.store.transaction(() => {
      const key={workspace,sessionId}
      const saved=this.sessionModeState(key)
      if (revision !== saved.revision || (saved.permission && permission !== saved.permission))
        fail('REVISION_CONFLICT','session permission already changed')
      if (!saved.permission) this.sessionPermission({...key,value:permission})
      return permission
    })
  }
  saveModeState({workspace,sessionId,value,changes={},activation}, exiting=false) {
    return this.store.transaction(() => {
      const previous=this.sessionModeState({workspace,sessionId})
      if (!Number.isSafeInteger(value?.revision) || value.revision !== previous.revision+1)
        fail('REVISION_CONFLICT','session mode already changed')
      if (exiting && (!previous.objective?.plan?.active ||
          (previous.objective.planActivation ?? null) !== activation ||
          value.plan?.active !== false || value.planActivation !== undefined))
        fail('REVISION_CONFLICT','plan was changed before switching kernels')
      const key={workspace,sessionId}
      if (exiting || changes.permission !== undefined)
        this.sessionPermission({...key,value:exiting ? 'read-only' : changes.permission})
      if (changes.preset !== undefined) this.sessionPreset({...key,value:changes.preset})
      if (changes.teamEnabled !== undefined) this.sessionTeam({...key,enabled:changes.teamEnabled})
      this.sessionObjectives({...key,value})
      this.store.db.prepare('INSERT OR REPLACE INTO session_mode_revisions VALUES (?,?,?)')
        .run(workspace,sessionId,value.revision)
      return value
    })
  }
  exitPlanReadOnly(request) {
    return this.saveModeState(request,true)
  }
  sessionPermission({workspace,sessionId,value}) {
    text(workspace,'workspace'); text(sessionId,'sessionId',100)
    const db=this.store.db
    if (value === undefined) return db.prepare('SELECT permission FROM session_permissions WHERE workspace=? AND session_id=?').get(workspace,sessionId)?.permission ?? null
    if (!['read-only','workspace-write','danger-full-access'].includes(value)) fail('INVALID_INPUT','invalid session permission')
    db.prepare('INSERT OR REPLACE INTO session_permissions VALUES (?,?,?)').run(workspace,sessionId,value)
    return value
  }
  title({workspace,sessionId,title,source,firstTurnId}) {
    text(workspace,'workspace');text(sessionId,'sessionId',256);text(title,'title',512)
    if(!['generated','custom'].includes(source))fail('INVALID_INPUT','invalid title source')
    return this.store.transaction(()=>{
      this.assertSessionActive({workspace,sessionId})
      const db=this.store.db,session=db.prepare('SELECT title FROM history_sessions WHERE workspace=? AND session_id=?').get(workspace,sessionId)
      const prior=db.prepare('SELECT title,source FROM session_titles WHERE workspace=? AND session_id=?').get(workspace,sessionId)
      if(source==='generated'){
        text(firstTurnId,'firstTurnId',256)
        const first=db.prepare('SELECT turn_id,turn_json FROM history_turns WHERE workspace=? AND session_id=? AND ordinal=1').get(workspace,sessionId)
        // Generated titles commit only once for this exact first turn. A user
        // rename wins even if the local 9B request was already in flight.
        if(!session||!first||first.turn_id!==firstTurnId||prior||session.title!==JSON.parse(first.turn_json).text.slice(0,80))return {updated:false,title:prior?.title??session?.title??null}
      }
      db.prepare('INSERT OR REPLACE INTO session_titles VALUES (?,?,?,?)').run(workspace,sessionId,title.trim(),source)
      db.prepare('UPDATE history_sessions SET title=? WHERE workspace=? AND session_id=?').run(title.trim(),workspace,sessionId)
      return {updated:true,title:title.trim()}
    })
  }
  close() { this.store.close() }
  isSessionPurged({workspace,sessionId}) {
    text(workspace,'workspace');text(sessionId,'sessionId',256)
    return !!this.store.db.prepare('SELECT 1 FROM purged_gui_sessions WHERE workspace=? AND session_id=?').get(workspace,sessionId)
  }
  assertSessionActive(params) {
    if(this.isSessionPurged(params))fail('SESSION_PURGED','conversation was deleted; start a new conversation')
  }
  purge({workspace,sessionId,expectedTurnCount,expectedUpdatedAt,beforeDelete}) {
    text(workspace,'workspace');text(sessionId,'sessionId',256)
    return this.store.transaction(()=>{
      const db=this.store.db,row=db.prepare('SELECT turn_count,updated_at FROM history_sessions WHERE workspace=? AND session_id=?').get(workspace,sessionId)
      if(row && (row.turn_count!==expectedTurnCount || row.updated_at!==expectedUpdatedAt))fail('REVISION_CONFLICT','conversation changed since deletion preview')
      const jobs=db.prepare("SELECT job_id,session_id,request_json,state FROM jobs WHERE json_extract(request_json,'$.workspace')=? AND json_extract(request_json,'$.guiSessionId')=?").all(workspace,sessionId)
      if(jobs.some(job=>!['completed','failed','cancelled','uncertain'].includes(job.state)))fail('RUN_CONFLICT','conversation still owns an active run')
      // The trusted storage owner can remove its files only after the same
      // SQLite writer has checked revisions/runs, while a new run is excluded.
      // Public JSON calls cannot supply a function or choose a storage path.
      const ownedBytes=beforeDelete?.()
      // 只删历史表会让持久 run 在手机重连时重建已删除会话；同一事务清理其事件与幂等账本。
      db.prepare('INSERT OR IGNORE INTO purged_gui_sessions VALUES (?,?,?)').run(workspace,sessionId,Date.now())
      const nativeSessions=new Set(),removedRunIds=[]
      for(const job of jobs){
        nativeSessions.add(job.session_id)
        removedRunIds.push(JSON.parse(job.request_json).requestId)
        db.prepare('DELETE FROM requests WHERE target_id=? OR event_id IN (SELECT event_id FROM events WHERE job_id=?)').run(job.job_id,job.job_id)
        db.prepare('DELETE FROM events WHERE job_id=?').run(job.job_id)
        db.prepare('DELETE FROM jobs WHERE job_id=?').run(job.job_id)
      }
      for(const nativeSession of nativeSessions){
        if(db.prepare('SELECT 1 FROM jobs WHERE session_id=? LIMIT 1').get(nativeSession))continue
        db.prepare('DELETE FROM requests WHERE target_id=?').run(nativeSession)
        db.prepare('DELETE FROM sessions WHERE session_id=?').run(nativeSession)
      }
      for(const table of ['history_turns','session_presets','native_preset_locks','session_titles','disabled_session_teams','session_objectives','session_mode_revisions','session_permissions','history_sessions'])db.prepare(`DELETE FROM ${table} WHERE workspace=? AND session_id=?`).run(workspace,sessionId)
      return {deleted:true,removedRunIds,...(ownedBytes!==undefined?{ownedBytes}:{})}
    })
  }
  reviseRunProjection({workspace,sessionId,turn}) {
    this.assertSessionActive({workspace,sessionId})
    // 仅服务端已提交run的后台投影可更新；用户文本和模型身份保持原记录。
    const prior=this.store.db.prepare('SELECT turn_json FROM history_turns WHERE workspace=? AND session_id=? AND turn_id=?').get(workspace,sessionId,turn.id)
    if(!prior)return false
    const stored=JSON.parse(prior.turn_json)
    const json=validateTurn(turn,stored.state==='completedSuccess'&&!stored.answer.trim()), digest=createHash('sha256').update(json).digest('hex')
    if(stored.text!==turn.text || stored.model!==turn.model || stored.started!==turn.started)fail('IDEMPOTENCY_CONFLICT','run identity changed')
    this.store.db.prepare('UPDATE history_turns SET digest=?,turn_json=? WHERE workspace=? AND session_id=? AND turn_id=?').run(digest,json,workspace,sessionId,turn.id)
    return true
  }
  replaceTail({workspace,sessionId,target,turn,nativeCompleted}) {
    // The old job and its events remain immutable. Replace only the materialized
    // head of this session after confirming its exact id in the same transaction.
    this.assertSessionActive({workspace,sessionId})
    const db=this.store.db, json=validateTurn(turn,nativeCompleted)
    if(Buffer.byteLength(json)>24*1024*1024)fail('TOO_LARGE','turn exceeds 24 MiB')
    const digest=createHash('sha256').update(json).digest('hex')
    const changed=db.prepare(`UPDATE history_turns SET turn_id=?, digest=?, turn_json=?
      WHERE workspace=? AND session_id=? AND turn_id=? AND ordinal=(
        SELECT turn_count FROM history_sessions WHERE workspace=? AND session_id=?)`)
      .run(turn.id,digest,json,workspace,sessionId,target,workspace,sessionId)
    if(changed.changes!==1)fail('REVISION_CONFLICT','session head changed')
    db.prepare('UPDATE history_sessions SET updated_at=max(updated_at,?) WHERE workspace=? AND session_id=?')
      .run(turn.ended,workspace,sessionId)
  }
  append({ workspace, sessionId, turn, expectedTurnCount, nativeCompleted = false }) {
    text(workspace, 'workspace'); text(sessionId, 'sessionId', 256)
    if (!Number.isSafeInteger(expectedTurnCount) || expectedTurnCount < 0) fail('INVALID_INPUT', 'expectedTurnCount is required')
    const json = validateTurn(turn, nativeCompleted), digest = createHash('sha256').update(json).digest('hex')
    if (Buffer.byteLength(json) > 24 * 1024 * 1024) fail('TOO_LARGE', 'turn exceeds 24 MiB')
    return this.store.transaction(() => {
      const db = this.store.db
      this.assertSessionActive({workspace,sessionId})
      const existing = db.prepare('SELECT digest FROM history_turns WHERE workspace=? AND session_id=? AND turn_id=?').get(workspace, sessionId, turn.id)
      const session = db.prepare('SELECT * FROM history_sessions WHERE workspace=? AND session_id=?').get(workspace, sessionId)
      if (existing) {
        if (existing.digest !== digest) fail('IDEMPOTENCY_CONFLICT', 'turn id already exists with different content')
        return { id: sessionId, turnCount: session.turn_count, appended: false }
      }
      const count = session?.turn_count ?? 0
      if (count !== expectedTurnCount) fail('REVISION_CONFLICT', 'session turn count has changed')
      if (!session) {
        const named=db.prepare('SELECT title FROM session_titles WHERE workspace=? AND session_id=?').get(workspace,sessionId)
        const step=turn.workflowStep
        const hint=typeof step?.name==='string' && (step.launch || step.actorId) && step.name.trim() || turn.text
        db.prepare('INSERT INTO history_sessions VALUES (?,?,?,?,?,?)').run(workspace, sessionId, named?.title??hint.slice(0, 80), turn.started, turn.ended, 0)
      }
      db.prepare('INSERT INTO history_turns VALUES (?,?,?,?,?,?)').run(workspace, sessionId, turn.id, count + 1, digest, json)
      db.prepare('UPDATE history_sessions SET turn_count=?, updated_at=? WHERE workspace=? AND session_id=?')
        .run(count + 1, Math.max(session?.updated_at ?? turn.ended, turn.ended), workspace, sessionId)
      return { id: sessionId, turnCount: count + 1, appended: true }
    })
  }
  fork({workspace,parent,turnId,sessionId}) {
    for(const [name,value] of Object.entries({parent,turnId,sessionId}))text(value,name,256)
    return this.store.transaction(()=>{
      const db=this.store.db
      this.assertSessionActive({workspace,sessionId:parent})
      this.assertSessionActive({workspace,sessionId})
      const target=db.prepare('SELECT ordinal FROM history_turns WHERE workspace=? AND session_id=? AND turn_id=?').get(workspace,parent,turnId)
      if(!target || db.prepare('SELECT 1 FROM history_sessions WHERE workspace=? AND session_id=?').get(workspace,sessionId))
        fail('REVISION_CONFLICT','分支位置已变化，请刷新会话')
      const now=Date.now()
      db.prepare("INSERT INTO history_sessions (workspace,session_id,title,created_at,updated_at,turn_count) SELECT workspace,?,title || ' · 分支',?,?,? FROM history_sessions WHERE workspace=? AND session_id=?")
        .run(sessionId,now,now,target.ordinal,workspace,parent)
      const copied=db.prepare('INSERT INTO history_turns (workspace,session_id,turn_id,ordinal,digest,turn_json) SELECT workspace,?,turn_id,ordinal,digest,turn_json FROM history_turns WHERE workspace=? AND session_id=? AND ordinal<=?')
        .run(sessionId,workspace,parent,target.ordinal)
      if(copied.changes!==target.ordinal)fail('REVISION_CONFLICT','分支历史不完整')
      return {sessionId,turnCount:target.ordinal}
    })
  }
  list({ workspace, limit, offset }) {
    text(workspace, 'workspace'); const [take, skip] = page(limit, offset)
    const sessions = this.store.db.prepare('SELECT session_id,title,created_at,updated_at,turn_count FROM history_sessions WHERE workspace=? ORDER BY updated_at DESC,session_id LIMIT ? OFFSET ?')
      .all(workspace, take, skip).map(row => ({ id: row.session_id, title: row.title, createdAt: row.created_at, updatedAt: row.updated_at, turnCount: row.turn_count }))
    return { sessions }
  }
  /** Search only this authorized workspace's stored user and assistant text. */
  search({ workspace, query = '', limit, offset, hiddenSessionIds = [] }) {
    text(workspace, 'workspace')
    if (typeof query !== 'string' || query.length > 512) fail('INVALID_INPUT', 'invalid search query')
    const needle = query.trim().toLocaleLowerCase(), [take, skip] = page(limit, offset)
    const rows = this.store.db.prepare(`SELECT s.session_id,s.title,s.created_at,s.updated_at,s.turn_count,t.turn_json
      FROM history_sessions s LEFT JOIN history_turns t ON s.workspace=t.workspace AND s.session_id=t.session_id
      WHERE s.workspace=? AND s.session_id NOT IN (SELECT value FROM json_each(?))
      ORDER BY s.updated_at DESC,s.session_id,t.ordinal`).iterate(workspace, JSON.stringify(hiddenSessionIds))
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
