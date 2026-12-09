// One child per approved MCP definition. The model supplies arguments, never connection details.
import { createHash } from 'node:crypto'
import { createInterface } from 'node:readline'
import { sdk, validator } from './sdk.mjs'
import { normalizeMcpToolDescriptor } from './gloom/descriptor.ts'
import { createMcpDeadline, remainingMcpDeadlineMs } from './gloom/timeout.ts'

const { Client } = sdk('client/index')
const { StdioClientTransport } = sdk('client/stdio')
const { StreamableHTTPClientTransport } = sdk('client/streamableHttp')
const MAX_FRAME = 2 * 1024 * 1024
const reader = createInterface({input: process.stdin, crlfDelay: Infinity})
let transport, client, config, running, closing = false, catalog = new Map()

function send(id, value, error) {
  const line = JSON.stringify({id, value, error})
  process.stdout.write((Buffer.byteLength(line) <= MAX_FRAME ? line : JSON.stringify({id,error:'size'})) + '\n')
}
function invalid(code) { throw Object.assign(new Error(code), {reason:code}) }

function makeTransport(options) {
  if (options.transport === 'stdio') {
    return new StdioClientTransport({command: options.command, args: options.args, cwd: process.cwd(),
      env: {...process.env}, stderr: 'ignore'})
  }
  if (options.transport !== 'http') invalid('config')
  const endpoint = new URL(options.url)
  if (endpoint.protocol !== 'http:' || !['127.0.0.1','[::1]'].includes(endpoint.hostname)
      || endpoint.username || endpoint.password || endpoint.search || endpoint.hash) invalid('config')
  return new StreamableHTTPClientTransport(endpoint, {
    fetch: (url, init) => {
      if (new URL(url).href !== endpoint.href) invalid('config')
      return fetch(url, {...init, redirect:'error', credentials:'omit'})
    },
    reconnectionOptions:{maxRetries:0,initialReconnectionDelay:250,maxReconnectionDelay:500,reconnectionDelayGrowFactor:1},
  })
}

async function tools(deadline, signal) {
  const map = new Map()
  let cursor
  for (let page = 0; page < 32; ++page) {
    const result = await client.listTools(cursor ? {cursor} : undefined,
      {signal, timeout:remainingMcpDeadlineMs(deadline,'list')})
    for (const tool of result.tools) {
      if (config.tools && !config.tools.includes(tool.name)) continue
      const d = normalizeMcpToolDescriptor(config.id, tool, config.timeoutMs)
      if (!d.visibility.includes('model') || tool.execution?.taskSupport === 'required') continue
      const name = d.name.length <= 64 ? d.name : d.name.slice(0,51)+'_'+createHash('sha256').update(d.name).digest('hex').slice(0,12)
      if (map.has(name)) invalid('duplicate')
      if (map.size >= 256) invalid('size')
      const descriptor = {name, originalName:d.toolName, description:(d.description || d.toolName).slice(0, 4096),
        inputSchema:d.inputSchema, annotations:d.annotations,
        nativeDescriptor:{...tool,name}}
      map.set(name, {descriptor, validate:validator(d.inputSchema),
        timeoutMs:Math.min(d.timeoutMs ?? config.timeoutMs, config.timeoutMs)})
    }
    if (!result.nextCursor) {
      const all = [...map.values()].map(t=>t.descriptor)
      if (Buffer.byteLength(JSON.stringify(all)) > MAX_FRAME - 1024) invalid('size')
      catalog = map
      return all
    }
    cursor = result.nextCursor
  }
  invalid('size')
}

async function perform(req, signal) {
  if (req.op === 'start' && !client) {
    config = req.config
    const deadline = createMcpDeadline(Math.min(config.timeoutMs, 12000))
    transport = makeTransport(config)
    client = new Client({name:'natsum',version:'0.2.0'},{capabilities:{}})
    client.onerror = () => {}
    client.onclose = () => { if (!closing) { catalog.clear(); reader.close(); process.exitCode = 1 } }
    await client.connect(transport, {signal, timeout:remainingMcpDeadlineMs(deadline,'connect')})
    if (!client.getServerCapabilities()?.tools) invalid('unsupported')
    return tools(deadline,signal)
  }
  if (req.op === 'list' && client) return tools(createMcpDeadline(Math.min(config.timeoutMs,12000)),signal)
  if (req.op !== 'call' || !client) invalid('config')
  const tool = catalog.get(req.name)
  if (!tool) invalid('missing')
  if (!tool.validate(req.arguments)) invalid('arguments')
  const result = await client.callTool(
    {name:tool.descriptor.originalName, arguments:req.arguments}, undefined,
    {signal, timeout:tool.timeoutMs, maxTotalTimeout:tool.timeoutMs})
  // Native kernels understand MCP content blocks and output schemas themselves.
  // Keep their images, audio, resources and structured results intact.
  if(req.native === true) return result
  const content = result.content.map(block => {
    if (block.type === 'text') return {type:'text', text:block.text}
    if (block.type === 'resource' && typeof block.resource?.text === 'string')
      return {type:'text', text:block.resource.text}
    if (block.type === 'resource_link') return {type:'text', text:block.uri}
    return {type:'text', text:'[MCP '+block.type+' · 当前文本模型不接收二进制内容]'}
  })
  return {content, isError:result.isError === true, structuredContent:result.structuredContent}
}

reader.on('line', line => {
  let req
  try { req = JSON.parse(line) } catch { return }
  if (req.op === 'cancel') {
    if (running?.id === req.id) running.controller.abort()
    return
  }
  if (running || closing) return send(req.id,undefined,'busy')
  const controller = new AbortController()
  running = {id:req.id, controller}
  perform(req,controller.signal).then(
    value=>send(req.id,value),
    error=>send(req.id,undefined,controller.signal.aborted ? 'cancelled' :
      error?.code === -32001 || error?.name === 'McpTimeoutError' ? 'timeout' :
      ['config','unsupported','missing','arguments','size','duplicate'].includes(error?.reason) ? error.reason : 'transport'),
  ).finally(()=>{ running = undefined })
})
async function close() {
  if (closing) return
  closing = true
  running?.controller.abort()
  const watchdog = setTimeout(()=>process.exit(0),1200)
  try {
    if (transport instanceof StreamableHTTPClientTransport && transport.sessionId) await transport.terminateSession().catch(()=>{})
    await client?.close().catch(()=>{})
  } finally { clearTimeout(watchdog); process.exit(0) }
}
reader.on('close',close)
process.once('SIGTERM',close)
process.once('SIGINT',close)
