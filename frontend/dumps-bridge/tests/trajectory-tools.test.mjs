import assert from 'node:assert/strict'
import test from 'node:test'
import { projectTurns } from '../src/trajectory-projection.ts'
import { deriveTrajectoryLayout } from '../../references/dumps/packages/client/ui-trajectory/src/client/layout.ts'
import { zh } from '../../references/dumps/packages/client/ui-trajectory/src/client/locales.ts'

const t = (key, fields = {}) => (zh[key] ?? key).replace(/\{(\w+)\}/g, (_, name) => fields[name])
const base = {id: 't', text: 'test', answer: '', reasoning: '', model: 'demo', started: 1000, state: 'running'}
const event = (id, name, parent, step = 1) => ({id, name, parent, step, started: 1100, state: 'running', summary: name})
const done = (tool, state = 'succeeded') => ({...tool, ended: 1450, state, result: 'reported result'})
const layout = ({eventNodes, ...other}) => deriveTrajectoryLayout({nodes: eventNodes, ...other}, t)
const rows = snapshot => layout(snapshot).flatMap(group => group.groups.flatMap(g => g.cells))

test('live nested delegate, finished sibling and MCP dispatch each appear once in Dumps layout', () => {
  const tools = [event('group', 'delegate_tasks'), event('a', 'subagent', 'group'),
    done(event('b', 'subagent', 'group')), done(event('read', 'read_file', 'a')),
    done(event('mcp', 'mcp__demo', undefined, 1), 'denied')]
  const snapshot = projectTurns([{...base, tools}])
  assert.equal(snapshot.partial.turn, 1)
  assert.deepEqual(snapshot.runningCalls.map(c => c.callId), ['group'])
  const calls = rows(snapshot).filter(c => c.callId !== undefined)
  assert.deepEqual(calls.map(c => c.callId), ['group', 'a', 'read', 'b', 'mcp'])
  assert.equal(calls[2].timeSeconds, 0.35)
  assert.equal(calls[4].isError, true)
  assert.equal(calls[4].outputDetail, 'reported result')
})

test('settled calls preserve step and turn placement, billing, and unknown times', () => {
  const tools = [done(event('g', 'delegate_tasks')), done(event('a', 'subagent', 'g')),
    {...done(event('z', 'write_file', undefined, 2), 'cancelled'), ended: undefined}]
  const snapshot = projectTurns([{...base, state: 'completedSuccess', tools, answer: 'done', ended: 2323,
    usage: {model_steps: 3, prompt_tokens: 120, completion_tokens: 15, cached_tokens: 100}},
    {...base, id: 'second', started: 2800, tools: [event('work', 'read_file')]}])
  const turns = layout(snapshot)
  assert.deepEqual(turns.map(row => row.turn), [1, 2])
  const calls = rows(snapshot).filter(c => c.callId)
  assert.deepEqual(calls.map(c => c.callId), ['g', 'a', 'z', 'work'])
  assert.equal(calls[2].timeSeconds, null)
  assert.deepEqual(snapshot.runningCalls.map(call => call.callId), ['work'])
  const final = rows(snapshot).find(c => c.outputDetail === 'done')
  assert.deepEqual([final.input, final.cacheRead, final.output], [20, 100, 15])
  assert.equal(snapshot.requests.length, 0)
})
