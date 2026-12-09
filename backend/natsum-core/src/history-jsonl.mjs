import { closeSync, constants, openSync } from 'node:fs'
import { createInterface } from 'node:readline'
import { once } from 'node:events'
import { ConversationHistory } from './history.mjs'

const dbPath = process.argv[2]
if (!dbPath) { process.stderr.write('A database path is required.\n'); process.exit(2) }
try {
  // New stores are private from their first creation; existing files are never chmodded.
  try { closeSync(openSync(dbPath, constants.O_CREAT | constants.O_EXCL | constants.O_WRONLY, 0o600)) }
  catch (error) { if (error?.code !== 'EEXIST') throw error }
  const history = new ConversationHistory(dbPath)
  try {
    const input = createInterface({ input: process.stdin, crlfDelay: Infinity })
    for await (const line of input) {
      let request, response
      try {
        if (Buffer.byteLength(line) > 32 * 1024 * 1024) throw Object.assign(new Error('request exceeds 32 MiB'), { code: 'TOO_LARGE' })
        request = JSON.parse(line)
        if (!request || typeof request !== 'object' || typeof request.id !== 'string' || !request.id.trim() || request.id.length > 256) throw Object.assign(new Error('id is required'), { code: 'INVALID_INPUT' })
        let value
        if (request.op === 'append') value = history.append(request)
        else if(request.op==='purge')value=history.purge(request)
        else if (request.op === 'search') value = history.search(request)
        else if (request.op === 'list') value = history.list(request)
        else if (request.op === 'appUsage') value = await history.appUsage(request)
        else if (request.op === 'usage') value = history.usage(request)
        else if (request.op === 'sessionPreset') value = history.sessionPreset(request)
        else if (request.op === 'sessionPresetLock') value = history.sessionPresetLock(request)
        else if (request.op === 'title') value = history.title(request)
        else if (request.op === 'sessionTeam') value = history.sessionTeam(request)
        else if (request.op === 'preferences') value = history.preferences(request)
        else if (request.op === 'load') value = history.load(request)
        else throw Object.assign(new Error('unknown operation'), { code: 'INVALID_OPERATION' })
        response = { id: request.id, ok: true, value }
      } catch (error) {
        response = { id: typeof request?.id === 'string' ? request.id : null, ok: false,
          error: { code: typeof error?.code === 'string' ? error.code : 'INVALID_INPUT', message: error instanceof Error ? error.message : 'request failed' } }
      }
      if (!process.stdout.write(JSON.stringify(response) + '\n')) await once(process.stdout, 'drain')
    }
  } finally { history.close() }
} catch (error) {
  process.stderr.write(`Unable to open Natsum history: ${error instanceof Error ? error.message : 'unknown error'}\n`)
  process.exitCode = 1
}
