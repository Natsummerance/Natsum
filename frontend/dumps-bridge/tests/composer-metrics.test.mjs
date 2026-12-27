import assert from 'node:assert/strict'
import test from 'node:test'
import { projectPerformance, selectPerformance, lastContext, contextBreakdownOf } from '../src/composer-metrics.ts'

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
test('two measured calls use their last context and count tokens and clocks once',()=>{
  const first={callId:'a',startedAt:100,firstTokenAt:200,endedAt:550,durationMs:450,
    usage:{prompt_tokens:15900,completion_tokens:121,cached_tokens:40}}
  const last={callId:'b',startedAt:680,firstTokenAt:880,endedAt:1020,durationMs:340,
    usage:{prompt_tokens:16000,completion_tokens:34,cached_tokens:15900}}
  const turn={...make('a',{prompt_tokens:31900,completion_tokens:155,cached_tokens:15940,modelRequestCount:2}),
    modelCalls:[{...first,usage:{}},first,last],tools:[{started:570,ended:660},{started:580,ended:650}]}
  const {sessionStats,tokenUsage}=projectPerformance([turn])
  assert.deepEqual(sessionStats,{turns:1,steps:2,llmMs:790,toolMs:160,ttftMs:300,ttftSteps:2,decodeMs:490,decodeTokens:155})
  assert.equal(tokenUsage.outputTokens,155)
  assert.equal(tokenUsage.uncachedInputTokens,15960)
  assert.equal(tokenUsage.cacheReadTokens,15940)
  assert.deepEqual(lastContext(turn,[{id:'demo',contextWindow:262144}]),{pressureTokens:16034,contextWindow:262144})
  assert.deepEqual(projectPerformance([{...turn,usage:undefined}]),{sessionStats,tokenUsage})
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
test('native cache buckets count once, compaction updates occupancy without an invented model step', () => {
  const catalog=[{id:'demo',contextWindow:1024}]
  const first=make('a',{input_tokens:42,cache_read_input_tokens:30,cache_creation_input_tokens:8,output_tokens:12,
    context_breakdown:{system_tokens:40,tools_tokens:30,message_tokens:22}})
  assert.deepEqual(lastContext(first,catalog),{pressureTokens:92,contextWindow:1024})
  assert.deepEqual(contextBreakdownOf([first]),{systemTokens:40,toolsTokens:30,messageTokens:22})
  const compact={...make('b',undefined),text:'/compact',compaction:{status:'success',origin:'manual',tokensAfter:35}}
  const get=selectPerformance({getSnapshot:()=>({sessionId:'a',turns:[first,compact]})},catalog)
  assert.equal(get().sessionStats.steps,1)
  assert.equal(get().contextPressure.pressureTokens,35)
  assert.equal(get().contextBreakdown,undefined)
  compact.compaction.status='failed'
  assert.equal(get().contextPressure.pressureTokens,92)
})
