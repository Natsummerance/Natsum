// Run after building the vendored engine: node --test backend/natsum-workflow/test-runner.mjs
// Model responses below are fixed test strings; no model service is contacted.
import test from 'node:test'
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'

const runner = fileURLToPath(new URL('./runner.mjs', import.meta.url))
const steps = [
  { id: 'first', label: '第一步', prompt: '先处理第一步。' },
  { id: 'second', label: '第二步', prompt: '再处理第二步。' },
]

async function startRunner(t) {
  const dir = await mkdtemp(join(tmpdir(), 'natsum-workflow-test-'))
  const child = spawn(process.execPath, [runner], {
    cwd: dir,
    env: { ...process.env, TMPDIR: dir, TMP: dir, TEMP: dir },
    stdio: ['pipe', 'pipe', 'pipe'],
  })
  const lines = createInterface({ input: child.stdout, crlfDelay: Infinity })[Symbol.asyncIterator]()
  let stderr = ''
  child.stderr.setEncoding('utf8')
  child.stderr.on('data', data => { stderr += data })
  const exited = new Promise(resolve => child.once('close', (code, signal) => resolve({ code, signal })))
  t.after(async () => {
    child.stdin.end()
    let timer
    try {
      await Promise.race([exited, new Promise(resolve => { timer = setTimeout(resolve, 2000) })])
      if (child.exitCode === null && child.signalCode === null) { child.kill('SIGKILL'); await exited }
    } finally {
      clearTimeout(timer)
      await rm(dir, { recursive: true, force: true })
    }
  })
  let nextId = 0
  return async command => {
    const id = `cmd-${++nextId}`
    child.stdin.write(`${JSON.stringify({ ...command, id })}\n`)
    let timer
    try {
      const line = await Promise.race([
        lines.next(),
        new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(`runner response timeout: ${command.op}`)), 15000) }),
      ])
      assert.equal(line.done, false, `runner exited without a response: ${stderr}`)
      const response = JSON.parse(line.value)
      assert.equal(response.id, id)
      return response
    } finally { clearTimeout(timer) }
  }
}

function ok(response) {
  assert.equal(response.ok, true, JSON.stringify(response.error))
  return response.value
}

async function until(call, runId, initial, type) {
  const events = [...initial.events]
  let pending = initial.pending
  for (let i = 0; i < 3 && pending && !events.some(event => event.type === type); i++) {
    const value = ok(await call({ op: 'poll', runId }))
    events.push(...value.events)
    pending = value.pending
  }
  assert.ok(events.some(event => event.type === type), `missing ${type}: ${JSON.stringify(events)}`)
  return { events, pending }
}

test('original engine requests two steps in order and returns both fixed results', { timeout: 60000 }, async t => {
  const call = await startRunner(t)
  const runId = 'ordered-run'
  const first = await until(call, runId, ok(await call({ op: 'start', runId, sessionId: 'test-session', templateId: 'sequential-v1', steps })), 'model_request')
  const firstRequests = first.events.filter(event => event.type === 'model_request')
  assert.equal(firstRequests.length, 1, 'second step must not start before the first result')
  assert.deepEqual([firstRequests[0].stepId, firstRequests[0].stepIndex, firstRequests[0].prompt], ['first', 0, steps[0].prompt])
  const second = await until(call, runId, ok(await call({ op: 'resolve', runId, requestId: firstRequests[0].requestId, result: { text: '固定结果一' } })), 'model_request')
  const secondRequests = second.events.filter(event => event.type === 'model_request')
  assert.equal(secondRequests.length, 1)
  assert.deepEqual([secondRequests[0].stepId, secondRequests[0].stepIndex, secondRequests[0].prompt], ['second', 1, steps[1].prompt])
  assert.notEqual(secondRequests[0].requestId, firstRequests[0].requestId)
  const final = await until(call, runId, ok(await call({ op: 'resolve', runId, requestId: secondRequests[0].requestId, result: { text: '固定结果二' } })), 'settlement')
  assert.equal(final.events.filter(event => event.type === 'model_request').length, 0)
  assert.deepEqual(final.events.find(event => event.type === 'settlement').settlement, { status: 'completed', artifact: ['固定结果一', '固定结果二'] })
  assert.equal(final.pending, false)
})

test('runner rejects caller-supplied scripts, lowered code, commands and unknown templates', { timeout: 20000 }, async t => {
  const call = await startRunner(t)
  const base = { op: 'start', runId: 'rejected-run', sessionId: 'test-session', templateId: 'sequential-v1', steps }
  for (const extra of [{ script: 'return 1' }, { lowered: 'return 1' }, { command: 'example' }, { templateId: 'custom' }]) {
    const response = await call({ ...base, ...extra })
    assert.equal(response.ok, false)
    assert.equal(response.error.code, 'INVALID_TEMPLATE')
  }
})

test('stopping a waiting step cancels its request and never starts the next step', { timeout: 60000 }, async t => {
  const call = await startRunner(t)
  const runId = 'stopped-run'
  const initial = await until(call, runId, ok(await call({ op: 'start', runId, sessionId: 'test-session', templateId: 'sequential-v1', steps })), 'model_request')
  const request = initial.events.find(event => event.type === 'model_request')
  assert.equal(request.stepId, 'first')
  const stopped = await until(call, runId, ok(await call({ op: 'cancel', runId })), 'settlement')
  assert.ok(stopped.events.some(event => event.type === 'model_cancel' && event.requestId === request.requestId))
  assert.equal(stopped.events.filter(event => event.type === 'model_request').length, 0)
  assert.equal(stopped.events.find(event => event.type === 'settlement').settlement.status, 'stopped')
  assert.equal(stopped.events.find(event => event.type === 'settlement').settlement.reason, 'user')
  assert.equal(stopped.pending, false)
  const late = await call({ op: 'resolve', runId, requestId: request.requestId, result: { text: '迟到结果' } })
  assert.equal(late.ok, false)
  assert.equal(late.error.code, 'NOT_FOUND')
})

test('Gloom definition, independent actors, actual dependency, artifact and progress', {timeout:40000}, async t=>{
  const {readFile}=await import('node:fs/promises')
  const definition=await readFile(new URL('../../examples/workflows/review.dwf.ts',import.meta.url),'utf8')
  const call=await startRunner(t),runId='native-test'
  const inspection=ok(await call({op:'inspect',definition})).inspection
  assert.equal(inspection.ok,true,JSON.stringify(inspection.diagnostics));assert.ok(inspection.graph.steps.length>=2)
  const first=await until(call,runId,ok(await call({op:'start',runId,sessionId:'session',templateId:'gloom-dwf-v1',
    digest:inspection.digest,definition,arguments:{topic:'fixture'}})),'model_request')
  const a=first.events.find(x=>x.type==='model_request')
  assert.match(a.prompt,/fixture/);assert.equal(a.persona.name,'起草')
  const next=await until(call,runId,ok(await call({op:'resolve',runId,requestId:a.requestId,result:{text:'draft fixture 42'}})),'model_request')
  const b=next.events.find(x=>x.type==='model_request')
  assert.notEqual(a.actorId,b.actorId);assert.match(b.prompt,/draft fixture 42/)
  const last=await until(call,runId,ok(await call({op:'resolve',runId,requestId:b.requestId,result:{text:'final fixture 42'}})),'settlement')
  assert.equal(last.events.find(x=>x.type==='artifact')?.text,'final fixture 42')
  const flow=[...first.events,...next.events,...last.events].filter(e=>e.type==='engine_event').map(e=>e.event)
  assert.equal(flow.find(e=>e.type==='artifact-published'&&e.artifact.kind==='table')?.artifact.spec.title,'角色进度')
  assert.deepEqual(flow.filter(e=>e.type==='report'&&e.artifactId==='actors').map(e=>e.item.role),['起草','复核'])
  assert.deepEqual(last.events.find(x=>x.type==='settlement').settlement,{status:'completed',artifact:'final fixture 42'})
})

test('Gloom world.run pins declared commands, requires per-run consent and reads only test workspace', {timeout:40000},async t=>{
  const {readFile,writeFile}=await import('node:fs/promises')
  const root=await mkdtemp(join(tmpdir(),'natsum-workflow-command-test-'))
  t.after(()=>rm(root,{recursive:true,force:true}))
  await writeFile(join(root,'sample.txt'),'one\ntwo\n')
  const definition=await readFile(new URL('../../examples/workflows/line-count.dwf.ts',import.meta.url),'utf8')
  const call=await startRunner(t)
  const check=ok(await call({op:'inspect',definition})).inspection
  assert.equal(check.ok,true,JSON.stringify(check.diagnostics));assert.deepEqual(check.commands,['wc'])
  const bad=ok(await call({op:'inspect',definition:definition.replace('"wc"','"unavailableExample"')})).inspection
  assert.equal(bad.ok,false);assert.ok(bad.diagnostics.some(d=>d.message.includes('unavailableExample')))
  const base={op:'start',templateId:'gloom-dwf-v1',sessionId:'session',digest:check.digest,definition,arguments:{path:'sample.txt'},
    permission:'read-only',workspaceRoot:root,allowWorkspace:true}
  for(const flags of [{allowCommands:false},{allowCommands:true,allowWorkspace:false}]){
    const denied=await call({...base,runId:'no-commands',...flags})
    assert.equal(denied.ok,false);assert.equal(denied.error.code,'COMMAND_APPROVAL_REQUIRED')
  }
  const runId='read-count'
  const good=await until(call,runId,ok(await call({...base,runId,allowCommands:true})),'settlement')
  const result=good.events.find(x=>x.type==='settlement').settlement
  assert.equal(result.status,'completed',JSON.stringify(result));assert.match(result.artifact,/^2(?:\s|$)/)
})
