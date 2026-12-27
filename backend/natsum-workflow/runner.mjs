import { randomUUID } from 'node:crypto'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import {fileURLToPath} from 'node:url'
import {inspect,prepare} from './dwf.mjs'
import {runWorkflowCommand} from './workflow-run-command.mjs'
import {savedJournal} from './saved-journal.mjs'
import { serializeSavedWorkflow } from './gloom/frontmatter.ts'
import { createInterface } from 'node:readline'
import { InMemoryJournalStore, WorkflowError } from './vendor/dynamic-workflow/dist/index.js'
import { runWorkflowScript } from './vendor/dynamic-workflow-runtime/dist/index.js'

// Legacy quick mode uses a fixed template. The Gloom mode separately reviews and lowers a .dwf.ts definition.
const loweredTemplate = count => [
  'const worker = __host.createActor("actor#1", "Natsum 单模型");',
  'const results = [];',
  ...Array.from({ length: count }, (_, i) => `results.push(await __host.ask("ask#${i + 1}", worker, __host.args.steps[${i}].prompt));`),
  'return results;',
].join('\n')
const runs = new Map()
const requests = new Map()
const maxSteps = 8
function fail(code, message) { throw Object.assign(new Error(message), { code }) }
function requireId(value, label) {
  if (typeof value !== 'string' || !/^[A-Za-z0-9_-]{1,128}$/.test(value)) fail('INVALID_INPUT', `${label} is invalid`)
  return value
}
function checkSteps(steps) {
  if (!Array.isArray(steps) || steps.length < 1 || steps.length > maxSteps) fail('INVALID_INPUT', 'steps must contain 1–8 steps')
  const ids = new Set()
  return steps.map(step => {
    if (!step || typeof step !== 'object') fail('INVALID_INPUT', 'invalid step')
    const id = requireId(step.id, 'step.id')
    if (ids.has(id)) fail('INVALID_INPUT', 'duplicate step id')
    ids.add(id)
    if (typeof step.label !== 'string' || !step.label.trim() || step.label.length > 128 ||
        typeof step.prompt !== 'string' || !step.prompt.trim() || step.prompt.length > 100000) fail('INVALID_INPUT', 'invalid step label or prompt')
    return { id, label: step.label, prompt: step.prompt }
  })
}
function push(run, event) {
  run.events.push(event)
  if (event.type === 'model_request' || event.type === 'settlement') {
    for (const wake of run.waiters) wake()
    run.waiters.clear()
  }
}
async function boundary(run) {
  if (!run.settled && !run.events.some(event => event.type === 'model_request' || event.type === 'settlement')) {
    await new Promise(resolve => {
      const wake = () => { clearTimeout(timer); run.waiters.delete(wake); resolve() }
      const timer = setTimeout(wake, run.saved ? (run.pending.size ? 50 : 500) : 10000)
      run.waiters.add(wake)
    })
  }
  run.saved?.save(run)
  return { events: run.events.splice(0), pending: !run.settled }
}
async function start(command, managed) {
  const runId = requireId(command.runId, 'runId')
  const sessionId = requireId(command.sessionId, 'sessionId')
  const dynamic=command.templateId==='gloom-dwf-v1'
  if ((!dynamic && command.templateId !== 'sequential-v1') || 'script' in command || 'lowered' in command || 'command' in command) fail('INVALID_TEMPLATE', 'unsupported workflow template or unexpected executable input')
  const storeId = managed ? 'saved:' + runId : runId
  const existing = runs.get(storeId)
  if (existing && !(managed?.restore === runId && existing.settled)) fail('RUN_CONFLICT', 'runId already exists')
  if (managed && (!dynamic || !Number.isSafeInteger(managed.limit) || managed.limit < 1)) fail('INVALID_INPUT','Invalid workflow settings')
  const program=dynamic?prepare(command.definition,command.digest,command.arguments??{}):null
  if(dynamic && process.platform!=='darwin') fail('SANDBOX_UNAVAILABLE','本机脚本执行需要 macOS 沙盒。')
  const steps = dynamic?[]:checkSteps(command.steps)
  if(runs.size>=128) {
    for(const [id,prior] of runs) if(prior.settled) {runs.delete(id);break}
    if(runs.size>=128) fail('RUN_LIMIT','工作流数量已达上限')
  }
  const actors=new Map(), retries=new Map()
  const mayRead = dynamic && command.allowWorkspace===true && typeof command.workspaceRoot==='string' &&
    ['read-only','workspace-write','danger-full-access'].includes(command.permission)
  const hasCommands=Boolean(program?.worldRunCommands.size)
  if(hasCommands && (!mayRead||command.allowCommands!==true)) fail('COMMAND_APPROVAL_REQUIRED','请在运行面板确认脚本声明的本地只读命令。')
  async function world(op,args) {
    if(!mayRead) throw new WorkflowError('DriverError','本次未授权工作流直接读取工作区')
    if(op==='run'){
      if(command.allowCommands!==true||!program.worldRunCommands.has(args[0])) throw new WorkflowError('DriverError','命令未获本次工作流批准')
      return await runWorkflowCommand(command.workspaceRoot,args,run.abort.signal)
    }
    const {readWorkspace} = await import('./workspace-io.mjs')
    return await readWorkspace(command.workspaceRoot,op,args,run.abort.signal)
  }
  const saved = managed && savedJournal(command, managed)
  const cwd = await mkdtemp(join(tmpdir(), 'natsum-workflow-'))
  const run = { runId, sessionId, steps, cwd, events: [], waiters: new Set(), pending: new Map(), abort: new AbortController(), settled: false, sequence: saved?.sequence ?? 0, saved }
  runs.set(storeId, run)
  const specs = program?.askSpecs ?? new Map(steps.map((_, i) => [`ask#${i + 1}`, { typed: false }]))
  const sitePhases = program?.sitePhases ?? new Map(steps.map((_, i) => [`ask#${i + 1}`, `步骤 ${i + 1}`]))
  void runWorkflowScript({
    lowered: program?.lowered ?? loweredTemplate(steps.length), args: program?.args ?? {steps},runId,cwd,
    ...(dynamic?{childSpawn:{argsPrefix:[fileURLToPath(new URL('./sandbox.mjs',import.meta.url))]},timeoutMs:30*60*1000}:{}),
    caps: { maxConcurrency: managed?.limit ?? 1 }, askSpecs: specs, sitePhases, validate: program?.validate ?? (() => []),
    ...(managed ? { parentSessionId: sessionId, scriptHash: command.digest, scriptText: program.inspection.script,
      name: managed.name, toolCallId: managed.toolCallId, resumedFrom: managed.resumedFrom,
      control: { bind(engine) { run.control = engine } } } : {}),
    worldRunCommands:command.allowCommands===true?program?.worldRunCommands:undefined,
    signal: run.abort.signal,
    makeDriver: sink => ({
      journal: saved?.journal ?? new InMemoryJournalStore(),
      createActorSession: async (actor,persona) => {
        if(dynamic&&persona.budget) throw new WorkflowError('DriverError','本机执行器不支持逐角色联网预算')
        const id=dynamic?actor.siteId+'@'+actor.ordinal:sessionId
        actors.set(id,{name:persona.name,system:persona.system,model:persona.model})
        return {id}
      },
      startAsk(_session, instance, message) {
        if(dynamic) {
          const dispatch=(problem)=>{
            if(run.abort.signal.aborted) return
            const requestId=randomUUID()
            const label=instance.siteId+'@'+instance.ordinal
            run.pending.set(requestId,{instance,sink,dynamic:true,message})
            retries.set(label,dispatch)
            let prompt=message.instructions
            if(message.typed) prompt+='\nReturn the result as valid JSON matching this schema: '+JSON.stringify(message.schema)
            if(problem) prompt+='\nThe prior result failed validation: '+JSON.stringify(problem)
            push(run,{type:'model_request',runId,sessionId,requestId,stepId:label,actorId:_session.id,persona:actors.get(_session.id),prompt})
          }
          sink.askExecuting(instance)
          dispatch()
          return
        }
        const index = Number(instance.siteId.slice(4)) - 1
        const step = steps[index]
        if (!step || message.typed || instance.ordinal !== 1) {
          sink.askFailed(instance, new WorkflowError('DriverError', 'Unexpected workflow model request'))
          return
        }
        const requestId = randomUUID()
        run.pending.set(requestId, { instance, sink })
        sink.askExecuting(instance)
        push(run, { type: 'model_request', runId, sessionId, requestId, stepId: step.id, stepIndex: index, prompt: message.instructions })
      },
      respondToSubmit(instance, verdict) {
        if(dynamic){
          const id=instance.siteId+'@'+instance.ordinal
          if(verdict.kind==='accept') retries.delete(id)
          else retries.get(id)?.(verdict.violations || '需要结构化结果')
          return
        }
        sink.askFailed(instance, new WorkflowError('DriverError', 'Typed submissions are not supported')) },
      cancelAsk(instance) {
        for (const [requestId, request] of run.pending) if (request.instance.siteId === instance.siteId && request.instance.ordinal === instance.ordinal) {
          run.pending.delete(requestId); push(run, { type: 'model_cancel', runId, requestId })
        }
      },
      async executeWorldRead(op,args) { return await world(op,args) },
      async executeArtifactPublish(request){
        const {id,version,op,opts}=request
        const data=op==='file'?await world('artifact-file',[request.path]):{text:request.content,contentType:'text/markdown'}
        if(!data||!['markdown','file'].includes(op)) throw Error('不支持此产物')
        if(op==='file'&&opts?.contentType!==undefined){
          if(typeof opts.contentType!=='string'||opts.contentType.length>128||!/^[-+a-zA-Z0-9.]+\/[-+a-zA-Z0-9.]+$/.test(opts.contentType)) throw Error('文件产物的 MIME 类型无效')
          data.contentType=opts.contentType
        }
        const bytes=op==='file'?Buffer.from(data.base64,'base64').length:Buffer.byteLength(data.text)
        if(bytes>(op==='file'?1024*1024:256*1024)) throw Error('工作流产物过大')
        const record={id,kind:op,version,title:opts?.title,description:opts?.description,primary:opts?.primary,
          contentType:data.contentType||'application/octet-stream',...(op==='file'?{sourcePath:request.path.split('/').pop()}:{}),bytes,uri:'natsum-workflow:'+runId+'/'+id+'/'+version,publishedAt:Date.now()}
        push(run,{type:'artifact',runId,record,...data})
        return record
      },
      emit(event) { push(run, { type: 'engine_event', runId, sequence: ++run.sequence, event }) },
    }),
  }).then(
    settlement => { run.settled = true; push(run, { type: 'settlement', runId, settlement }) },
    error => { run.settled = true; push(run, { type: 'settlement', runId, settlement: { status: 'failed', error: error instanceof Error ? error.message : 'workflow failed' } }) },
  ).finally(() => rm(cwd, { recursive: true, force: true }).catch(() => {}))
  return boundary(run)
}
async function command(input, managed) {
  if (!input || typeof input !== 'object') fail('INVALID_INPUT', 'command is required')
  // "managed" is host-only. The public /workflow endpoint never accepts this
  // operation, nor can public requests poll or resolve a host-owned ask.
  if (!managed && input.op === 'managed') return command(input.request, input.managed)
  if(input.op==='inspect' && input.saved){
    const definition=serializeSavedWorkflow(input.saved.meta,input.saved.script)
    return {definition,inspection:inspect(definition),events:[],pending:false}
  }
  if(input.op==='inspect') return {inspection:inspect(input.definition),events:[],pending:false}
  if (input.op === 'start') return start(input, managed)
  const run = runs.get((managed ? 'saved:' : '') + requireId(input.runId, 'runId'))
  if (!run) fail('NOT_FOUND', 'workflow run not found')
  if (managed && input.op === 'retune') {
    if (!Number.isSafeInteger(input.limit) || input.limit < 1) fail('INVALID_INPUT', 'Invalid concurrency')
    const changed = !run.settled && run.control?.setMaxConcurrency(input.limit) === true
    run.saved.save(run)
    return { changed }
  }
  if (input.op === 'poll') return boundary(run)
  if (input.op === 'cancel') { if (!run.settled) run.abort.abort('user'); return boundary(run) }
  if (input.op !== 'resolve' && input.op !== 'reject') fail('INVALID_OPERATION', 'unknown operation')
  const pending = run.pending.get(requireId(input.requestId, 'requestId'))
  if (!pending) fail('NOT_FOUND', 'model request is no longer pending')
  if (input.op === 'resolve') {
    if (typeof input.result?.text !== 'string' || !input.result.text.trim() || input.result.text.length > 8 * 1024 * 1024) fail('INVALID_INPUT', 'model result text is required')
    run.pending.delete(input.requestId)
    if(pending.dynamic && pending.message.typed){
      let value=input.result.text.trim()
      if(/^\x60\x60\x60(?:json)?\s/i.test(value)) value=value.replace(/^\x60\x60\x60(?:json)?\s*/i,'').replace(/\s*\x60\x60\x60$/,'')
      try {value=JSON.parse(value)} catch {}
      pending.sink.askSubmitAttempted(pending.instance,value)
    } else pending.sink.askTurnEnded(pending.instance, input.result.text)
  } else {
    if (typeof input.error !== 'string' || !input.error.trim() || input.error.length > 4096) fail('INVALID_INPUT', 'error is required')
    run.pending.delete(input.requestId)
    pending.sink.askFailed(pending.instance, new WorkflowError('DriverError', input.error))
  }
  return boundary(run)
}

const lines = createInterface({ input: process.stdin, crlfDelay: Infinity })
for await (const line of lines) {
  let input
  try {
    if (Buffer.byteLength(line) > 10 * 1024 * 1024) fail('TOO_LARGE', 'request is too large')
    input = JSON.parse(line); const id = requireId(input?.id, 'id')
    const signature = JSON.stringify(input)
    const prior = requests.get(id)
    if (prior && prior.signature !== signature) fail('IDEMPOTENCY_CONFLICT', 'id is already bound to another command')
    const response = prior?.response ?? await command(input).then(value => ({ id, ok: true, value }))
    if (!prior) { if(requests.size>=512) requests.delete(requests.keys().next().value); requests.set(id, { signature, response }) }
    process.stdout.write(JSON.stringify(response) + '\n')
  } catch (error) {
    process.stdout.write(JSON.stringify({ id: typeof input?.id === 'string' ? input.id : null, ok: false,
      error: { code: error?.code ?? 'INVALID_INPUT', message: error instanceof Error ? error.message : 'workflow error' } }) + '\n')
  }
}
for (const run of runs.values()) if (!run.settled) run.abort.abort('interrupted')

