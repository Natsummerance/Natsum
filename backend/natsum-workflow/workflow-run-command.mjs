// Fixed, non-interpreting macOS utilities available to an approved Gloom world.run.
// A verified snapshot is piped to stdin: commands never receive a workspace path to open.
import { execFile } from 'node:child_process'
import { realpath } from 'node:fs/promises'
import { isAbsolute } from 'node:path'
import { readWorkspace } from './workspace-io.mjs'
import { WORLD_READ_CAPS } from './vendor/dynamic-workflow/dist/facade/world-read-caps.js'

const programs = new Map([['pwd','/bin/pwd'], ['wc','/usr/bin/wc'], ['head','/usr/bin/head'], ['tail','/usr/bin/tail']])
export const fixedCommands = Object.freeze([...programs.keys()])
const maxOutput = Math.min(WORLD_READ_CAPS.runStdoutMaxBytes, WORLD_READ_CAPS.runStderrMaxBytes)

const profile = String.raw`(version 1)
(deny default)
(import "system.sb")
(allow file-read-metadata)
(allow file-read-data (literal (param "WORKSPACE")) (literal (param "PROGRAM")) (subpath "/System/Library") (subpath "/usr/lib") (subpath "/usr/share/locale"))
(allow file-map-executable (literal (param "PROGRAM")))
(allow process-exec (literal (param "PROGRAM")))
(allow sysctl-read)`

function commandArgs(cmd, argv) {
  if (!Array.isArray(argv) || argv.length > 16 ||
      !argv.every(a => typeof a === 'string' && a.length <= 4096 && !a.includes('\0')))
    throw new Error('命令参数须为至多 16 个有效字符串')
  if (cmd === 'pwd') {
    if (argv.length) throw new Error('pwd 仅支持显示当前工作区路径')
    return {options:[]}
  }
  const options = argv.slice(0, -1)
  const file = argv.at(-1)
  const delimiter = options.at(-1) === '--'
  if (delimiter) options.pop()
  if (!file || file === '-' || (file.startsWith('-') && !delimiter))
    throw new Error(cmd + ' 需要一个工作区内的普通文件')
  if (cmd === 'wc') {
    if (options.some(a => !/^-[lwcm]+$/.test(a))) throw new Error('wc 只支持 -l、-w、-c、-m')
  } else if (options.length && !(options.length === 2 && /^-[nc]$/.test(options[0]) && /^\d{1,8}$/.test(options[1]))) {
    throw new Error(cmd + ' 支持 -n 行数或 -c 字节数')
  }
  return {options, file}
}

function outputMode(opts) {
  if (!opts || typeof opts !== 'object' || Array.isArray(opts) ||
      Object.keys(opts).some(key => key !== 'output' && key !== 'timeoutMs')) throw new Error('world.run 选项无效')
  const mode = opts.output ?? 'full'
  if (mode === 'full' || mode === 'discard') return mode
  if (typeof mode === 'object' && Object.keys(mode).length === 1 && Number.isInteger(mode.tail) &&
      mode.tail >= 1 && mode.tail <= maxOutput) return mode.tail
  throw new Error('output 需要 full、discard 或 {tail: 1 至 16777216}')
}

function execute(cmd, options, cwd, data, signal) {
  return new Promise((resolve, reject) => {
    const program = programs.get(cmd)
    const child = execFile('/usr/bin/sandbox-exec', ['-D','PROGRAM=' + program,'-D','WORKSPACE=' + cwd,'-p',profile,program,...options],
      {cwd, signal, killSignal:'SIGKILL', encoding:'buffer', maxBuffer:maxOutput,
        env:{PATH:'/usr/bin:/bin', HOME:'/var/empty', LC_ALL:'en_US.UTF-8'}}, (err, stdout, stderr) => {
        if (signal.aborted) { reject(signal.reason); return }
        if (err && !Number.isInteger(err.code)) { reject(err); return }
        resolve({exitCode:err?.code ?? 0, stdout, stderr})
      })
    child.stdin.on('error', () => {}) // head can close its pipe after the first line.
    child.stdin.end(data)
  })
}

function shape(bytes, mode) {
  if (mode === 'discard') return ''
  return (typeof mode === 'number' ? bytes.subarray(-mode) : bytes).toString('utf8')
}

export async function runWorkflowCommand(root, args, signal) {
  signal?.throwIfAborted()
  if (process.platform !== 'darwin' || typeof root !== 'string' || !isAbsolute(root)) throw new Error('需要 macOS 本机工作区')
  if (!Array.isArray(args) || args.length < 1 || args.length > 3 || !programs.has(args[0]))
    throw new Error('工作流没有此固定只读命令')
  const [cmd, argv = [], opts = {}] = args
  const {options, file} = commandArgs(cmd, argv)
  const mode = outputMode(opts)
  const timeout = opts.timeoutMs ?? WORLD_READ_CAPS.runDefaultTimeoutMs
  if (!Number.isSafeInteger(timeout) || timeout < 1 || timeout > 2147483647) throw new Error('timeoutMs 超出本机计时器范围')
  const timeoutSignal = AbortSignal.timeout(timeout)
  const effective = signal ? AbortSignal.any([signal, timeoutSignal]) : timeoutSignal
  const cwd = await realpath(root)
  effective.throwIfAborted()
  let data
  if (file) {
    const snapshot = await readWorkspace(cwd, 'artifact-file', [file], effective)
    data = Buffer.from(snapshot.base64, 'base64')
  }
  const result = await execute(cmd, options, cwd, data, effective)
  // BSD wc prints its one operand's name. Its actual input is stdin to pin exactly the permitted bytes.
  if (cmd === 'wc' && result.exitCode === 0)
    result.stdout = Buffer.concat([result.stdout.subarray(0, result.stdout.length - 1), Buffer.from(' ' + file + '\n')])
  return {exitCode:result.exitCode, stdout:shape(result.stdout, mode), stderr:shape(result.stderr, mode)}
}
