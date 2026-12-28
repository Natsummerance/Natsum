// Gloom owns child creation, cancellation and the journal. Only the evaluator
// varies. Do not fall back to an unsandboxed generated Node entry.
import {existsSync,realpathSync} from 'node:fs'
import {join} from 'node:path'
import {fileURLToPath} from 'node:url'

const folder=fileURLToPath(new URL('.',import.meta.url))
const pi=join(folder,'../natsum-pi/node_modules/quickjs-wasi')
const sourcePi=join(folder,'../../../../toolchains/node-tools/pi/node_modules/quickjs-wasi')

export function portableChild(cwd) {
  const candidates=existsSync(join(folder,'../../packaging/pi-assets.py'))?[pi,sourcePi]:[pi]
  const runtime=candidates.find(dir=>existsSync(join(dir,'quickjs.wasm')))
  if(!runtime) throw Object.assign(Error('缺少工作流隔离组件，请修复 Natsum 安装或准备 Pi 依赖。'),{code:'SANDBOX_UNAVAILABLE'})
  const base=realpathSync(runtime)
  const read=[...new Set([cwd,realpathSync(cwd),base,join(folder,'vendor/dynamic-workflow-runtime/dist')])]
  return {argsPrefix:['--max-old-space-size=128','--permission', ...read.map(p=>'--allow-fs-read='+p),
    join(folder,'isolated-cell.mjs'),base]}
}

export function workflowChild(cwd) {
  if(process.platform==='darwin') return {argsPrefix:[join(folder,'sandbox.mjs')]}
  if(process.platform==='win32'||process.platform==='linux') return portableChild(cwd)
  throw Object.assign(Error('当前系统没有可用的工作流隔离组件。'),{code:'SANDBOX_UNAVAILABLE'})
}
