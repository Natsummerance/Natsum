// Host-side boundary for Gloom's files.*, git.* and artifact.file operations.
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { isAbsolute } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseGitLog, parseGitStatusPorcelainV2 } from './workspace-io-git.mjs'
import { WORLD_READ_CAPS } from './vendor/dynamic-workflow/dist/facade/world-read-caps.js'

const bundledPython = fileURLToPath(new URL('../../../../toolchains/bin/python3', import.meta.url))
const python = existsSync(bundledPython) ? bundledPython : '/usr/bin/python3'
const helper = fileURLToPath(new URL('./workspace-io.py', import.meta.url))
const helperDirectory = fileURLToPath(new URL('.', import.meta.url))
const operations = new Set(['read', 'glob', 'grep', 'git-changed-files', 'git-diff', 'git-status', 'git-log', 'artifact-file'])

function exchange(root, op, args, signal) {
  return new Promise((resolve, reject) => {
    const child = spawn(python, ['-I', '-B', helper], {
      cwd: helperDirectory,
      detached: true,
      env: { PATH: '/usr/bin:/bin', LC_ALL: 'C' },
      stdio: ['pipe', 'pipe', 'ignore'],
    })
    const chunks = []
    let bytes = 0
    let stopped

    // The helper's group contains only this request and its active rg or Git command.
    // Terminating the group also cancels a nested command when the workflow is closed.
    function stop(reason) {
      if (stopped) return
      stopped = reason
      if (child.pid) {
        try { process.kill(-child.pid, 'SIGKILL') } catch { /* The request already exited. */ }
      }
    }
    const abort = () => stop(signal?.reason ?? new Error('工作流读取已取消'))
    const timer = setTimeout(() => stop(new Error('工作区读取超时，请缩小搜索或 Git 范围')), 14000)
    signal?.addEventListener('abort', abort, { once: true })
    if (signal?.aborted) abort()

    child.stdout.on('data', chunk => {
      bytes += chunk.length
      if (bytes > 4 * 1024 * 1024) stop(new Error('工作区数据超过本次读取上限'))
      if (!stopped) chunks.push(chunk)
    })
    child.on('error', error => { stopped = error })
    // Closing an aborted helper may close the pipe before the tiny request has drained.
    child.stdin.on('error', () => {})
    child.once('close', code => {
      clearTimeout(timer)
      signal?.removeEventListener('abort', abort)
      if (stopped || code !== 0) {
        reject(stopped ?? new Error('工作区读取服务不可用'))
        return
      }
      try {
        const result = JSON.parse(Buffer.concat(chunks).toString('utf8'))
        if (!result.ok) throw Object.assign(new Error(result.message), { code: result.code })
        resolve(result.value)
      } catch (error) {
        reject(error)
      }
    })
    child.stdin.end(JSON.stringify({ root, op, args, limits: WORLD_READ_CAPS }))
  })
}

export async function readWorkspace(root, op, args, signal) {
  signal?.throwIfAborted()
  if (typeof root !== 'string' || !isAbsolute(root) || !operations.has(op) || !Array.isArray(args)) {
    throw new Error('工作流缺少有效工作区或读取操作')
  }
  const validArgument = value => value == null || typeof value === 'number' ||
    (typeof value === 'string' && Buffer.byteLength(value) <= 8192)
  if (args.length > 2 || !args.every(validArgument)) throw new Error('工作区读取参数无效')

  const value = await exchange(root, op, args, signal)
  if (op === 'git-status') return parseGitStatusPorcelainV2(value, '')
  if (op === 'git-log') return parseGitLog(value)
  return value
}
