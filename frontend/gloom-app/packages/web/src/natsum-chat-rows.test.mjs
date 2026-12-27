import test from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
const require = createRequire(import.meta.url)
const esbuild = require('esbuild')
const { outputFiles } = await esbuild.build({entryPoints:[new URL('./natsum-chat.ts', import.meta.url).pathname],
  bundle:true, platform:'node', format:'esm', target:'node20', write:false})
const { toGloomRows } = await import('data:text/javascript;base64,'+Buffer.from(outputFiles[0].contents).toString('base64'))

// 子代理行合成：agents.py 桥/DSH 发 subagent，zcode（Claude 系）发 Agent。
// 两种命名都必须产出配对的 toolCall + subagent 行（原生子代理卡片按 parentToolCallId 关联）。
test('subagent tool calls produce paired toolCall and subagent rows for both kernel names', () => {
  const tool = (name, extra = {}) => ({ id: 'tool-' + name, name, state: 'succeeded', started: 1200, ended: 1300,
    summary: name + ' summary', result: 'fixture result', ...extra })
  const turn = { id: 'turn-1', text: 'fixture', answer: 'done', model: 'fixture', started: 1000, ended: 2000,
    state: 'completedSuccess', tools: [tool('subagent', { role: '研究员', task: '调查子代理' }), tool('Agent'), tool('read')] }
  const rows = toGloomRows([turn])
  const kinds = rows.map(row => row.kind)
  assert.deepEqual(kinds, ['turnHeader', 'userInput', 'toolCall', 'subagent', 'toolCall', 'subagent', 'toolCall', 'assistantText'],
    'subagent 与 Agent 工具行后各跟一条 subagent 行；普通 read 工具行没有')
  const agentCard = rows.find(row => row.kind === 'subagent' && row.parentToolCallId === 'tool-subagent')
  assert.equal(agentCard.subagentType, '研究员')
  assert.equal(agentCard.summaryText, '调查子代理')
  assert.equal(agentCard.status, 'success')
  const zcodeCard = rows.find(row => row.kind === 'subagent' && row.parentToolCallId === 'tool-Agent')
  assert.ok(zcodeCard, 'zcode 的 Agent 工具调用也合成子代理行')
  assert.equal(zcodeCard.summaryText, 'Agent summary')
  const agentToolRow = rows.find(row => row.kind === 'toolCall' && row.toolName === 'Agent')
  assert.equal(agentToolRow.input.description, 'Agent summary')
  assert.equal(agentToolRow.input.subagent_type, '助理')
  // 槽位连续：子代理行各占一个整数槽位，rowId/createdAtSeq 不冲突。
  const ids = rows.map(row => row.rowId)
  assert.equal(new Set(ids).size, ids.length)
})

test('running subagent tool stays running and failed ones map to failed status', () => {
  const turn = { id: 'turn-2', text: 'fixture', answer: '', model: 'fixture', started: 1000, state: 'running',
    tools: [{ id: 'live', name: 'subagent', state: 'running', started: 1100, role: '助理', task: '长任务' },
            { id: 'dead', name: 'Agent', state: 'failed', started: 1100, ended: 1200, result: 'boom' }] }
  const rows = toGloomRows([turn])
  const live = rows.find(row => row.kind === 'subagent' && row.parentToolCallId === 'live')
  const dead = rows.find(row => row.kind === 'subagent' && row.parentToolCallId === 'dead')
  assert.equal(live.status, 'running')
  assert.equal(dead.status, 'failed')
})
test('native background results keep the answer but cannot manufacture a user row or retry command', () => {
  const base={id:'origin-test',text:'<task-notification>fixture</task-notification>',answer:'37',reasoning:'',
    state:'completedSuccess',started:2,ended:4,usage:{completion_tokens:1}}
  const originMeta={backgroundSource:'subagent',workId:'test-agent',title:'Read file',subagentResult:{status:'completed'}}
  for(const meta of [originMeta,undefined]){
    const rows=toGloomRows([{...base,origin:'backgroundResult',originMeta:meta}])
    assert.equal(rows[0].origin,'backgroundResult')
    assert.deepEqual(rows[0].originMeta,meta)
    assert(!rows.some(r=>r.kind==='userInput'||r.actions?.canRetry||r.actions?.canEdit))
    assert.equal(rows.find(r=>r.kind==='assistantText').text,'37')
    assert(!JSON.stringify(rows).includes('task-notification'))
  }
  const ordinary=toGloomRows([{...base,originMeta}])
  assert.equal(ordinary[0].origin,'userInput')
  assert.equal(ordinary[0].originMeta,undefined)
  assert.equal(ordinary.find(r=>r.kind==='userInput').text,base.text)
})
