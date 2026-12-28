// Windows/Linux. This dedicated process runs the original Gloom childMain.
// Only QuickJS inside the pinned WASM sees the workflow. The generated entry
// is a data envelope and MUST NOT be evaluated or imported by Node.
import {createHash} from 'node:crypto'
import {readFileSync,realpathSync,statSync} from 'node:fs'
import {dirname,join,sep} from 'node:path'
import {createInterface} from 'node:readline'
import {pathToFileURL} from 'node:url'
import {childMain} from './vendor/dynamic-workflow-runtime/dist/child-source.js'
import {CELL_STREAMS_BOOTSTRAP} from './vendor/dynamic-workflow-runtime/dist/child-cell-streams.js'

const [, , runtime, entry]=process.argv
const MiB=1024*1024
const runFolder=realpathSync.native(process.cwd())+sep+'.zcode'+sep+'workflow-runs'
if(!process.permission || dirname(realpathSync.native(entry))!==runFolder || statSync(entry).size>4*MiB)
  throw Error('工作流隔离入口无效')
const source=readFileSync(entry,'utf8')
const payloadLine=source.split('\n').find(line=>line.startsWith('export const payload = '))
if(!payloadLine?.endsWith(';')) throw Error('工作流启动数据无效')
const payload=JSON.parse(payloadLine.slice('export const payload = '.length,-1))
if(typeof payload?.lowered!=='string'||typeof payload.run?.id!=='string') throw Error('工作流脚本无效')

// quickjs-wasi@3.6.2, already in the Pi dependency lock. Check the adapter
// too, before importing it. Never resolve modules from the project or PATH.
function checked(relative,digest) {
  const data=readFileSync(join(runtime,relative))
  if(createHash('sha256').update(data).digest('hex')!==digest) throw Error('工作流隔离组件校验失败')
  return data
}
checked('dist/index.js','91fcfc11e7f7372f3aee8d4373c0d4f969baac5cd12648663971550054217ae8')
checked('dist/extensions.js','9662299693f6ddd8d56d6e2f91b4bd2202e2cfebe06e834bf9a2b16fa15c4e08')
checked('dist/version.js','14dd0021bd1ba1f786a9833abd01b89c90a4175959d3b37b4d3bb62027a0b38d')
checked('dist/wasi-shim.js','79af15cf5158d181d11021158abb22541fd6d35beca569652317859819960eac')
const wasm=await WebAssembly.compile(checked('quickjs.wasm','d4c9375f2b1ca4dc95f72c8aa2982a7a9951ac8011490d79c6582df732b4bbd9'))
const {QuickJS}=await import(pathToFileURL(join(runtime,'dist/index.js')))

// No Node WASI, preopens, module loader, extensions, file descriptors, stdio,
// network, environment or process APIs. Keep the reactor's clock and entropy.
const denied=()=>8 // WASI EBADF
const blocked={fd_write:denied,fd_seek:denied,fd_close:denied,fd_fdstat_get:denied}
const allowed=new Set(['clock_time_get','random_get',...Object.keys(blocked)])
for(const item of WebAssembly.Module.imports(wasm)) {
  if(item.module==='wasi_snapshot_preview1'&&!allowed.has(item.name)) throw Error('工作流隔离组件请求了额外权限')
}
let deadline=Infinity
const qjs=await QuickJS.create({wasm, memoryLimit:96*MiB, maxStackSize:512*1024,
  timezoneOffset:0, wasi:()=>blocked, interruptHandler:()=>performance.now()>deadline})

// One turn ends at a host await. Waiting for an actor never consumes the CPU
// allowance. Gloom separately enforces the run deadline and kills on abort.
function turn(label,action) {
  deadline=performance.now()+5000
  try {
    const result=action()
    qjs.executePendingJobs()
    return result
  } catch(error) {
    throw Error(label+': '+String(error.message).slice(0,512))
  } finally {
    const timedOut=performance.now()>deadline
    deadline=Infinity
    if(timedOut) throw Error('工作流单步执行超时')
  }
}

let remaining=64*MiB
const cell={
  createContext(scope) {
    for(const key of ['__argsJson','__runJson']) {
      qjs.newString(scope[key]).consume(value=>qjs.setProp(qjs.global,key,value))
    }
    qjs.newFunction('__send',value=>{
      if(!value?.isString) throw Error('工作流消息类型无效')
      const line=value.toString()
      const size=Buffer.byteLength(line)
      remaining-=size+1
      if(size>16*MiB||remaining<0||/[\r\n]/.test(line)) throw Error('工作流消息过长或格式无效')
      scope.__send(line)
      return qjs.undefined
    }).consume(fn=>qjs.setProp(qjs.global,'__send',fn))
    qjs.newFunction('__finish',()=>{
      scope.__finish()
      return qjs.undefined
    }).consume(fn=>qjs.setProp(qjs.global,'__finish',fn))
  },
  runInContext(code,scope,{filename}) {
    const value=turn(filename,()=>qjs.evalCode(code,filename))
    if(filename==='workflow-script.js') return value
    value.dispose()
    if(filename!=='workflow-streams.js') return
    // Capture trusted Gloom callbacks once before guest code can replace them.
    const deliver=qjs.global.getProp('__deliver')
    const execute=qjs.global.getProp('__execute')
    const stalled=qjs.global.getProp('__checkStalled')
    scope.__deliver=line=>turn('deliver',()=>qjs.newString(line).consume(arg=>qjs.callFunction(deliver,qjs.undefined,arg).dispose()))
    scope.__execute=fn=>turn('execute',()=>fn.consume(arg=>qjs.callFunction(execute,qjs.undefined,arg).dispose()))
    scope.__checkStalled=()=>turn('checkStalled',()=>qjs.callFunction(stalled,qjs.undefined).consume(result=>result.toBoolean()))
  }
}
void childMain({payload,streamsBootstrap:CELL_STREAMS_BOOTSTRAP,vm:cell,createInterface,stdin:process.stdin,stdout:process.stdout})
