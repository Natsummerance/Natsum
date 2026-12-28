// Host-side boundary for Gloom's files.*, git.* and artifact.file operations.
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { dirname, isAbsolute, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseGitLog, parseGitStatusPorcelainV2 } from './workspace-io-git.mjs'
import { WORLD_READ_CAPS } from './vendor/dynamic-workflow/dist/facade/world-read-caps.js'

const bundledPython = fileURLToPath(new URL('../../../../toolchains/bin/python3', import.meta.url))
const helper = fileURLToPath(new URL('./workspace-io.py', import.meta.url))
const helperDirectory = fileURLToPath(new URL('.', import.meta.url))
const windows = process.platform==='win32'
const appPython = join(dirname(process.execPath),'..','python',windows?'python.exe':'bin/python3.13')
const python = [appPython,process.env.NATSUM_PYTHON,bundledPython].find(p=>p&&isAbsolute(p)&&existsSync(p))
  ?? (windows?'python.exe':'/usr/bin/python3')
// The Python workspace service resolves the local MCP host at import time.
// Inherit this exact runtime without extending the workflow's restricted PATH.
const helperEnv = {NATSUM_NODE:process.execPath,PATH: windows?join(process.env.SystemRoot||'C:\\Windows','System32'):'/usr/bin:/bin',LC_ALL:'C'}
for (const key of ['NATSUM_GIT', 'GIT_EXEC_PATH', 'GIT_TEMPLATE_DIR',
    ...(windows?['SYSTEMROOT','WINDIR','COMSPEC','TEMP','TMP','SYSTEMDRIVE','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS']:[])])
  if(process.env[key]) helperEnv[key]=process.env[key]
const operations = new Set(['read', 'glob', 'grep', 'git-changed-files', 'git-diff', 'git-status', 'git-log', 'artifact-file'])

function exchange(root, op, args, signal) {
  return new Promise((resolve, reject) => {
    const child = spawn(python, ['-I', '-B', '-X','utf8',helper], {
      cwd: helperDirectory,
      detached: !windows,windowsHide:true,
      env: helperEnv,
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
        try { if(windows) child.kill('SIGKILL'); else process.kill(-child.pid, 'SIGKILL') } catch { /* The request already exited. */ }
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
