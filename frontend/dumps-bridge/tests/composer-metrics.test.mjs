import assert from 'node:assert/strict'
import test from 'node:test'
import { projectPerformance, selectPerformance, lastContext } from '../src/composer-metrics.ts'

const make = (id, usage) => ({id, usage, state: 'completedSuccess', model: 'demo', started: 42, firstToken: 299, ended: 300})
test('Dumps token/time pairs, real zeroes and disjoint cache buckets', () => {
  const a = make('a', {completion_tokens: 10, prompt_tokens: 80, generation_tokens_per_second: 200, time_to_first_token: 0, cached_tokens: 20, total_time: 0.5})
  const b = make('b', {completion_tokens: 15, prompt_tokens: 120, generation_duration: 0.2, generation_tokens_per_second: 75, time_to_first_token: 0.23,
    prompt_tokens_details: {cached_tokens: 5}, model_steps: 2, tool_duration: 0.44, total_time: 1.1})
  const {sessionStats: s, tokenUsage: u} = projectPerformance([a, b])
  assert.deepEqual(s, {turns: 2, steps: 3, llmMs: 1600, toolMs: 440, ttftMs: 230, ttftSteps: 2, decodeMs: 250, decodeTokens: 25})
  assert.equal(u.uncachedInputTokens,175)
  assert.equal(u.cacheReadTokens,25)
  assert.equal(u.outputTokens,25)
  assert.equal(u.partial,false)
})
test('Do not extrapolate a near-instant batch response or hallucinate cache hit', () => {
  const p=projectPerformance([make('a', {completion_tokens: 900})])
  assert.equal(p.sessionStats.decodeMs,0)
  assert.equal(p.tokenUsage.partial,true)
  assert.equal(p.tokenUsage.inputKnown,false)
  assert.equal(p.tokenUsage.cacheKnown,false)
})
test('single session owner, no rerender on text delta, real last request rather than accumulated usage', () => {
  const usage = {prompt_tokens: 500,completion_tokens: 120,model_steps: 4}
  const last = make('a',usage)
  const state = {turns:[last],sessionId:'a'}
  const catalog = [{id:'demo',contextWindow:1024}]
  const get=selectPerformance({getSnapshot:()=>state},catalog)
  const initial=get()
  assert.equal(lastContext(last,catalog),undefined)
  last.answer='Hello'
  assert.equal(initial,get())
  usage.last_prompt_tokens=230
  usage.last_completion_tokens=21
  assert.deepEqual(get().contextPressure,{pressureTokens:251,contextWindow:1024})
  state.sessionId='b'
  state.turns=[]
  assert.equal(get().sessionStats.turns,0)
  assert.equal(get().current,undefined)
})
