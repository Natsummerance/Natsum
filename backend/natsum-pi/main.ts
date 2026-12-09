// Run one upstream Pi agent loop using a caller-owned JSONL text transport.
import { createInterface } from 'node:readline'
import { runTools } from './tool-loop.ts'
import { runAgentLoop } from './upstream/packages/agent/src/agent-loop.ts'
import { AssistantMessageEventStream } from './upstream/packages/ai/src/utils/event-stream.ts'
import type { AgentEvent, AgentMessage, AgentLoopConfig, StreamFn } from './upstream/packages/agent/src/types.ts'
import type { AssistantMessage, AssistantMessageEvent } from './upstream/packages/ai/src/types.ts'

interface TextMessage { role: 'system' | 'user' | 'assistant'; content: string }
interface Request { model: string; messages: TextMessage[]; stream: true; reasoning_effort?: string; stream_options?: object; max_tokens?: number; [key: string]: unknown }
type Inbound = { kind: 'text' | 'reasoning'; text: string } | { kind: 'usage'; usage: Record<string, unknown> } | { kind: 'done' } | { kind: 'error'; message: string }

const lines = createInterface({ input: process.stdin, crlfDelay: Infinity })
const iterator = lines[Symbol.asyncIterator]()
const write = (frame: object) => process.stdout.write(`${JSON.stringify(frame)}\n`)

// Only plain-text messages cross this boundary; no tool or command surface exists.
function readRequest(value: unknown): Request {
  if (typeof value !== 'object' || value === null) throw new Error('请求必须是对象')
  const input = value as Record<string, unknown>
  if (typeof input.model !== 'string' || !input.model || input.stream !== true || !Array.isArray(input.messages) || !input.messages.length) throw new Error('请求缺少模型、流选项或消息')
  if (input.reasoning_effort !== undefined && typeof input.reasoning_effort !== 'string') throw new Error('思考档位无效')
  if (input.tools !== undefined || input.functions !== undefined || input.tool_choice !== undefined || input.function_call !== undefined) throw new Error('当前 Pi 路由不支持工具或命令')
  for (const value of input.messages) {
    if (typeof value !== 'object' || value === null) throw new Error('消息格式无效')
    const message = value as Record<string, unknown>
    if (!['system', 'user', 'assistant'].includes(String(message.role)) || typeof message.content !== 'string') throw new Error('仅支持纯文本消息')
    if (message.tool_calls !== undefined || message.function_call !== undefined) throw new Error('不支持工具调用消息')
  }
  if ((input.messages.at(-1) as Record<string, unknown>).role !== 'user') throw new Error('最后一条消息必须来自用户')
  return input as Request
}

function toPiMessage(message: TextMessage, model: string): AgentMessage {
  if (message.role === 'assistant') return {
    role: 'assistant', content: [{ type: 'text', text: message.content }], api: 'openai-completions',
    provider: 'omlx', model, usage: emptyUsage(), stopReason: 'stop', timestamp: 0,
  } as AgentMessage
  return { role: message.role, content: message.content, timestamp: 0 } as AgentMessage
}

// Pi requires numerical usage fields internally; only the provider's raw usage is sent to the caller.
function emptyUsage() {
  return { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } }
}

async function main() {
  const first = await iterator.next()
  if (first.done) throw new Error('缺少请求')
  const input=JSON.parse(first.value)
  if(input.kind === 'begin_agent'){
    const payload=readRequest(input.payload)
    if(!Array.isArray(input.tools)) throw Error('工具目录无效')
    await runTools({payload,tools:input.tools},iterator,write)
    lines.close()
    return
  }
  const payload = readRequest(input)
  let providerUsage: Record<string, unknown> | undefined
  const streamFn: StreamFn = () => {
    const stream = new AssistantMessageEventStream()
    const message: AssistantMessage = { role: 'assistant', content: [], api: 'openai-completions', provider: 'omlx',
      model: payload.model, usage: emptyUsage(), stopReason: 'stop', timestamp: Date.now() }
    write({ kind: 'request', payload })
    void (async () => {
      let active: 'text' | 'reasoning' | undefined
      let index = -1
      const push = (event: AssistantMessageEvent) => stream.push(event)
      const closeBlock = () => {
        if (active === 'text') push({ type: 'text_end', contentIndex: index, content: (message.content[index] as { text: string }).text, partial: message })
        if (active === 'reasoning') push({ type: 'thinking_end', contentIndex: index, content: (message.content[index] as { thinking: string }).thinking, partial: message })
      }
      try {
        push({ type: 'start', partial: message })
        while (true) {
          const line = await iterator.next()
          if (line.done) throw new Error('模型流在完成前中断')
          const frame = JSON.parse(line.value) as Inbound
          if (frame.kind === 'error') throw new Error(frame.message)
          if (frame.kind === 'done') break
          if (frame.kind === 'usage') { providerUsage = frame.usage; continue }
          if ((frame.kind !== 'text' && frame.kind !== 'reasoning') || typeof frame.text !== 'string') throw new Error('模型流格式无效')
          if (!frame.text) continue
          if (active !== frame.kind) {
            closeBlock(); active = frame.kind; index = message.content.length
            if (active === 'text') { message.content.push({ type: 'text', text: '' }); push({ type: 'text_start', contentIndex: index, partial: message }) }
            else { message.content.push({ type: 'thinking', thinking: '' }); push({ type: 'thinking_start', contentIndex: index, partial: message }) }
          }
          if (active === 'text') {
            ;(message.content[index] as { text: string }).text += frame.text
            push({ type: 'text_delta', contentIndex: index, delta: frame.text, partial: message })
          } else {
            ;(message.content[index] as { thinking: string }).thinking += frame.text
            push({ type: 'thinking_delta', contentIndex: index, delta: frame.text, partial: message })
          }
        }
        closeBlock(); push({ type: 'done', reason: 'stop', message })
      } catch (reason) {
        message.stopReason = 'error'
        message.errorMessage = reason instanceof Error ? reason.message : String(reason)
        push({ type: 'error', reason: 'error', error: message })
      }
    })()
    return stream
  }
  const messages = payload.messages.map(message => toPiMessage(message, payload.model))
  const prompt = messages.pop()!
  // No tool list is exposed, so the Pi loop has nothing it can execute.
  const config = { model: { id: payload.model, api: 'openai-completions', provider: 'omlx' },
    ...(payload.reasoning_effort === undefined ? {} : { reasoning: payload.reasoning_effort }),
    convertToLlm: async (value: AgentMessage[]) => value } as AgentLoopConfig
  let failure: string | undefined
  await runAgentLoop([prompt], { messages, tools: [] }, config, (event: AgentEvent) => {
    if (event.type === 'message_update') {
      const change = event.assistantMessageEvent
      if (change.type === 'text_delta') write({ kind: 'text', text: change.delta })
      if (change.type === 'thinking_delta') write({ kind: 'reasoning', text: change.delta })
    } else if (event.type === 'message_end' && event.message.role === 'assistant') {
      if (event.message.stopReason === 'error' || event.message.stopReason === 'aborted') failure = event.message.errorMessage ?? '模型流失败'
      if (providerUsage) write({ kind: 'usage', usage: providerUsage })
    }
  }, undefined, streamFn)
  if (failure) write({ kind: 'error', message: failure })
  else write({ kind: 'done' })
  lines.close()
}

main().catch(reason => {
  write({ kind: 'error', message: reason instanceof Error ? reason.message : String(reason) })
  lines.close()
  process.exitCode = 1
})
