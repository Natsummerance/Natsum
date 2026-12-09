import { kernelUrl } from '../natsum-mcp/kernel-url.mjs'
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'

const restoredCli = fileURLToPath(new URL('./node_modules/@deepseek-ai/dsh/lib/bin.js', import.meta.url))
const sharedCli = fileURLToPath(new URL('../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js', import.meta.url))
const cli = existsSync(restoredCli) ? restoredCli : sharedCli
const patch = fileURLToPath(new URL('./natsum.patch.yml', import.meta.url))
const emit = value => process.stdout.write(`${JSON.stringify(value)}\n`)
let active
let temporary
let interrupted = false

async function cleanup() {
  if (active && active.exitCode === null && active.signalCode === null) {
    active.kill('SIGTERM')
    const child = active
    await Promise.race([new Promise(resolve => child.once('close', resolve)), new Promise(resolve => setTimeout(resolve, 1000))])
    if (child.exitCode === null && child.signalCode === null) child.kill('SIGKILL')
  }
  active = undefined
  if (temporary) { await rm(temporary, { recursive: true, force: true }); temporary = undefined }
}
for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => {
  interrupted = true
  void cleanup().finally(() => process.exit(signal === 'SIGINT' ? 130 : 143))
})

function relay() {
  const value = process.env.NATSUM_OPENAI_BASE_URL
  if (!value || !process.env.NATSUM_OPENAI_API_KEY) throw new Error('Natsum 本机中继地址或密钥未提供')
  let url
  try { url = new URL(value) } catch { throw new Error('Natsum 本机中继地址无效') }
  if (!['http:', 'https:'].includes(url.protocol) || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) || url.username || url.password || url.search || url.hash) {
    throw new Error('只允许无凭据的本机中继地址')
  }
  return value
}

function input(payload) {
  if (!payload || typeof payload !== 'object' || typeof payload.model !== 'string' || !payload.model.trim()) throw new Error('请求缺少 model')
  if (!Array.isArray(payload.messages)) throw new Error('请求缺少 messages')
  const last = payload.messages.at(-1)
  if (!last || last.role !== 'user' || typeof last.content !== 'string' || !last.content.trim()) throw new Error('最后一条消息必须是非空纯文本 user 消息')
  if (payload.reasoning_effort !== undefined && !['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'].includes(payload.reasoning_effort)) throw new Error('不支持的思考强度')
  if (payload.max_tokens !== undefined && (!Number.isSafeInteger(payload.max_tokens) || payload.max_tokens <= 0)) throw new Error('max_tokens 必须为正整数')
  return { model: payload.model, prompt: last.content, effort: payload.reasoning_effort, maxTokens: payload.max_tokens }
}

// DSH's pi-ai adapter reports uncached input and omits only zero cache fields.
function openAIUsage(usage) {
  const out = {}
  if (Number.isFinite(usage.inputTokens)) out.prompt_tokens = usage.inputTokens + (usage.cacheReadTokens ?? 0) + (usage.cacheWriteTokens ?? 0)
  if (Number.isFinite(usage.outputTokens)) out.completion_tokens = usage.outputTokens
  if (Number.isFinite(usage.cacheReadTokens)) out.cached_tokens = usage.cacheReadTokens
  if (Number.isFinite(usage.totalTokens)) out.total_tokens = usage.totalTokens
  return out
}

async function execute(payload) {
  const request = input(payload)
  const baseURL = relay()
  const endpoint = kernelUrl()
  if (!existsSync(cli)) throw new Error('DSH 项目内依赖未安装')
  temporary = await mkdtemp(join(tmpdir(), 'natsum-dsh-'))
  const env = {
    HOME: temporary, DSH_HOME: join(temporary, 'dsh'), TMPDIR: temporary,
    PATH: `${dirname(process.execPath)}:/usr/bin:/bin`, LANG: 'en_US.UTF-8',
    NODE_PATH: fileURLToPath(new URL('./node_modules', import.meta.url)),
    NATSUM_OPENAI_BASE_URL: baseURL,
    NATSUM_OPENAI_API_KEY: process.env.NATSUM_OPENAI_API_KEY,
    NATSUM_MODEL: request.model,
    ...(endpoint && { NATSUM_KERNEL_MCP_URL: endpoint.href }),
    ...(request.maxTokens === undefined ? {} : { NATSUM_MAX_OUTPUT_TOKENS: String(request.maxTokens) }),
  }
  const child = active = spawn(process.execPath, [cli, '--profile', 'sdk-minimal', '--patch', patch], {
    cwd: temporary, env, stdio: ['pipe', 'pipe', 'pipe'],
  })
  // Do not forward runtime diagnostics: upstream errors can include endpoint details or secrets.
  child.stderr.resume()
  child.stdin.on('error', () => {})
  const pending = new Map()
  let sequence = 0, failed, sawMessage = false
  child.on('error', () => { failed = 'DSH 无法启动'; for (const p of pending.values()) p.reject(new Error(failed)); pending.clear() })
  child.on('exit', () => { for (const p of pending.values()) p.reject(new Error('DSH 进程提前退出')); pending.clear() })
  createInterface({ input: child.stdout, crlfDelay: Infinity }).on('line', line => {
    let frame
    try { frame = JSON.parse(line) } catch { return }
    if (frame.id !== undefined && pending.has(frame.id)) {
      const waiter = pending.get(frame.id); pending.delete(frame.id)
      if (frame.error) waiter.reject(new Error('DSH 请求失败'))
      else waiter.resolve(frame.result)
      return
    }
    if (frame.id !== undefined && frame.method) {
      child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id: frame.id, error: { code: -32601, message: 'Unsupported' } })}\n`)
      return
    }
    if (frame.method !== 'session.event' || frame.params?.sessionId !== 'natsum') return
    const event = frame.params.event
    if (event?.type === 'turn/end' && event.data?.reason?.kind !== 'completed') failed = 'DSH 模型任务未完成'
    if (event?.type !== 'assistant/message') return
    sawMessage = true
    for (const block of event.data?.message?.content ?? []) {
      if (block?.type === 'text' && typeof block.text === 'string' && block.text) emit({ kind: 'text', text: block.text })
      if (block?.type === 'reasoning' && typeof block.text === 'string' && block.text) emit({ kind: 'reasoning', text: block.text })
    }
    const usage = event.data?.usage
    if (usage && typeof usage === 'object') emit({ kind: 'usage', usage: openAIUsage(usage) })
  })
  const rpc = (method, params, timeoutMs) => new Promise((resolve, reject) => {
    const id = ++sequence
    const timer = setTimeout(() => { pending.delete(id); reject(new Error('DSH 请求超时')) }, timeoutMs)
    pending.set(id, { resolve: value => { clearTimeout(timer); resolve(value) }, reject: error => { clearTimeout(timer); reject(error) } })
    child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id, method, params })}\n`)
  })
  try {
    await rpc('initialize', { cwd: temporary, provider: 'natsum', model: request.model, ...(request.effort === undefined ? {} : { reasoningEffort: request.effort }), ...(request.maxTokens === undefined ? {} : { maxTokens: request.maxTokens }) }, 60000)
    await rpc('session/prompt', { sessionId: 'natsum', contentBlocks: [{ type: 'text', text: request.prompt }] }, 60000)
    await rpc('session/wait', { sessionId: 'natsum' }, 1800000)
    if (failed) throw new Error(failed)
    if (!sawMessage) throw new Error('DSH 未返回助手消息')
    emit({ kind: 'done' })
  } finally { await cleanup() }
}

if (process.argv.includes('--help') || process.argv.includes('--version')) {
  process.stdout.write('Natsum DSH runner 0.1 (DSH 0.2.3-alpha.4)\n')
} else {
  const lines = createInterface({ input: process.stdin, crlfDelay: Infinity })
  for await (const line of lines) {
    if (interrupted) break
    try {
      if (Buffer.byteLength(line) > 10 * 1024 * 1024) throw new Error('请求过大')
      await execute(JSON.parse(line))
    } catch (error) {
      await cleanup()
      const message = error instanceof SyntaxError ? '请求 JSON 无效' : error instanceof Error ? error.message : 'DSH 执行失败'
      emit({ kind: 'error', message })
    }
  }
}
