import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, rm, stat } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { spawn } from 'node:child_process'
import { ConversationHistory } from '../src/history.mjs'

async function temporary(t) {
  const dir = await mkdtemp(join(tmpdir(), 'natsum-history-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  return join(dir, 'history.sqlite')
}
const turn = (id, overrides = {}) => ({ id, text: `request ${id}`, answer: `response ${id}`, reasoning: '', model: 'model-id', effort: 'high', started: 100, ended: 200, state: 'completedSuccess', ...overrides })
const code = expected => error => error?.code === expected

test('public history cannot forge an empty native terminal confirmation',async t=>{
  const path=await temporary(t)
  const [response]=await callBridge(path,[{id:'empty-native',op:'append',workspace:'/fixture',sessionId:'fixture',expectedTurnCount:0,nativeCompleted:true,turn:turn('empty-native',{answer:''})}])
  assert.equal(response.ok,false)
  assert.equal(response.error.code,'INVALID_INPUT')
})

function callBridge(path, requests) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [new URL('../src/history-jsonl.mjs', import.meta.url).pathname, path], { stdio: ['pipe', 'pipe', 'pipe'] })
    let stdout = '', stderr = ''
    child.stdout.setEncoding('utf8'); child.stderr.setEncoding('utf8')
    child.stdout.on('data', chunk => { stdout += chunk }); child.stderr.on('data', chunk => { stderr += chunk })
    child.on('error', reject)
    child.on('close', status => {
      if (status !== 0) return reject(new Error(`bridge exit ${status}: ${stderr}`))
      try { resolve(stdout.trim().split('\n').map(line => JSON.parse(line))) } catch (error) { reject(error) }
    })
    child.stdin.end(requests.map(request => JSON.stringify(request)).join('\n') + '\n')
  })
}

test('JSONL appends idempotently, restores a long turn, and isolates workspaces', async t => {
  const path = await temporary(t), body = turn('turn-1', { answer: '长文本'.repeat(700000), reasoning: 'reason' })
  const args = { workspace: '/workspace-a', sessionId: 'client-session', expectedTurnCount: 0, turn: body }
  const [saved, retry, conflict, listing, loaded, isolated] = await callBridge(path, [
    { id: '1', op: 'append', ...args },
    { id: '2', op: 'append', ...args },
    { id: '3', op: 'append', ...args, turn: { ...body, answer: 'changed' } },
    { id: '4', op: 'list', workspace: '/workspace-a' },
    { id: '5', op: 'load', workspace: '/workspace-a', sessionId: 'client-session' },
    { id: '6', op: 'load', workspace: '/workspace-b', sessionId: 'client-session' },
  ])
  assert.equal(saved.value.appended, true); assert.equal(retry.value.appended, false)
  assert.equal(conflict.error.code, 'IDEMPOTENCY_CONFLICT')
  assert.equal(listing.value.sessions[0].id, 'client-session'); assert.equal(listing.value.sessions[0].turnCount, 1)
  assert.equal(loaded.value.turns[0].answer, body.answer); assert.equal(loaded.value.turns[0].reasoning, 'reason')
  assert.equal(isolated.error.code, 'NOT_FOUND')
  assert.equal((await stat(path)).mode & 0o777, 0o600)
})

test('independent processes serialize competing appends and reject stale revisions', async t => {
  const path = await temporary(t)
  const init = new ConversationHistory(path); init.close()
  const base = { op: 'append', workspace: '/same', sessionId: 's', expectedTurnCount: 0 }
  const [a, b] = await Promise.all([
    callBridge(path, [{ ...base, id: 'a', turn: turn('a') }]),
    callBridge(path, [{ ...base, id: 'b', turn: turn('b') }]),
  ])
  const results = [a[0], b[0]]
  assert.equal(results.filter(result => result.ok).length, 1)
  assert.equal(results.find(result => !result.ok).error.code, 'REVISION_CONFLICT')
  const history = new ConversationHistory(path)
  assert.equal(history.load({ workspace: '/same', sessionId: 's' }).turns.length, 1)
  history.close()
})

test('history rejects nonterminal turns and requires exact workspace and revision', async t => {
  const history = new ConversationHistory(await temporary(t)); t.after(() => history.close())
  const base = { workspace: '/a', sessionId: 's', expectedTurnCount: 0 }
  assert.throws(() => history.append({ ...base, turn: turn('running', { state: 'running' }) }), code('INVALID_INPUT'))
  history.append({ ...base, turn: turn('one') })
  assert.throws(() => history.append({ ...base, turn: turn('two') }), code('REVISION_CONFLICT'))
  history.append({ ...base, expectedTurnCount: 1, turn: turn('two', { state: 'completedInterrupted', answer: '', error: '状态待确认' }) })
  assert.equal(history.load({ workspace: '/a', sessionId: 's' }).turns[1].state, 'completedInterrupted')
  assert.deepEqual(history.list({ workspace: '/b' }).sessions, [])
  assert.throws(() => history.load({ workspace: '/b', sessionId: 's' }), code('NOT_FOUND'))
})

test('workspace search matches titles and user/assistant text, pages results and never exposes reasoning', async t => {
  const history = new ConversationHistory(await temporary(t)); t.after(() => history.close())
  history.append({ workspace: '/a', sessionId: 'one', expectedTurnCount: 0,
    turn: turn('one', { text: 'First Title', answer: 'a UNIQUE answer and 唯一汉字', reasoning: 'secret-only', started: 100, ended: 200 }) })
  history.append({ workspace: '/a', sessionId: 'two', expectedTurnCount: 0,
    turn: turn('two', { text: 'Another unique request', answer: 'second response', started: 300, ended: 400 }) })
  history.append({ workspace: '/b', sessionId: 'private', expectedTurnCount: 0,
    turn: turn('private', { text: 'unique other workspace', started: 500, ended: 600 }) })
  const first = history.search({ workspace: '/a', query: 'UnIqUe', limit: 1 })
  assert.equal(first.total, 2); assert.equal(first.hasMore, true); assert.equal(first.sessions[0].id, 'two')
  const second = history.search({ workspace: '/a', query: 'unique', limit: 1, offset: 1 })
  assert.equal(second.sessions[0].id, 'one'); assert.match(second.sessions[0].searchSnippet, /UNIQUE/)
  assert.equal(second.hasMore, false)
  assert.equal(history.search({ workspace: '/a', query: '汉字' }).sessions[0].id, 'one')
  assert.equal(history.search({ workspace: '/a', query: 'first title' }).sessions[0].id, 'one')
  assert.equal(history.search({ workspace: '/a', query: 'secret-only' }).total, 0)
  assert.equal(history.search({ workspace: '/b', query: 'unique' }).total, 1)
  assert.equal(history.search({ workspace: '/a', query: '' }).total, 2)
  assert.throws(() => history.search({ workspace: '/a', query: 'x'.repeat(513) }), code('INVALID_INPUT'))
})
