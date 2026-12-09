// Original Gloom saved-definition grammar and display projection; original compiler, lowering and scheduler from ZCode.
import {createHash} from 'node:crypto'
import {parseSavedWorkflow} from './gloom/frontmatter.ts'
import {validateWorkflowArgs} from './gloom/args.ts'
import {boundCausalityGraph} from './gloom/create-workflow-graph-bounds.ts'
import {analyzeWorkflowScript,createWorkflowProgram,collectSites,collectWorldRunCommands,synthesizeAskSchemas,buildAskSpecs,lowerWorkflow,
  collectSitePhases} from './vendor/dynamic-workflow/dist/index.js'
import {fixedCommands} from './workflow-run-command.mjs'
import Ajv from 'ajv'
const ajv=new Ajv({strict:false,allErrors:true,validateFormats:false})
const cache=new Map()
export const fingerprint=text=>createHash('sha256').update(text).digest('hex')
const diag=message=>({line:1,column:1,message})
export function inspect(source){
  if(typeof source!=='string'||Buffer.byteLength(source)>128*1024) return {ok:false,diagnostics:[diag('定义限 128 KiB，须为 Gloom .dwf.ts 文本')]}
  const digest=fingerprint(source)
  if(cache.has(digest)) return cache.get(digest)
  const parsed=parseSavedWorkflow(source)
  if(!parsed.ok) return {ok:false,diagnostics:[diag(parsed.reason+' · '+parsed.detail)]}
  const analysis=analyzeWorkflowScript(parsed.script)
  const errors=analysis.diagnostics.map(e=>({...e,line:e.line+parsed.bodyLineOffset}))
  const result={ok:false,digest,script:parsed.script,meta:parsed.meta,diagnostics:errors,modelReferences:analysis.modelReferences,
    artifacts:analysis.declaredArtifacts,graph:analysis.causality?boundCausalityGraph(analysis.causality,analysis.flow,analysis.handoff):null}
  if(analysis.ok){
    const program=createWorkflowProgram(parsed.script),table=collectSites(program)
    const {diagnostics,schemas}=synthesizeAskSchemas(program,table)
    errors.push(...diagnostics.map(e=>({...e,line:e.line+parsed.bodyLineOffset})))
    if(table.holes.length) errors.push(diag('本机工作流宿主尚未接入运行中补写 hole 的编辑器，请先补齐脚本。'))
    const {commands}=collectWorldRunCommands(program,table)
    result.commands=commands
    for(const name of commands) if(!fixedCommands.includes(name)) errors.push(diag('此宿主不允许命令 '+name+'。可选只读命令为 '+fixedCommands.join('、')+'。'))
    const checker=program.program.getTypeChecker()
    const budgets=table.actors.filter(a=>{const input=a.call.arguments[1];return input&&checker.getTypeAtLocation(input).getProperty('budget')})
    if(budgets.length) errors.push(diag('本机执行器不支持逐角色覆盖联网预算。'))
    result.operations=[...new Set(table.worldReads.map(x=>x.op))]
    result.askCount=table.asks.length
    if(!errors.length){
      result.ok=true
      const lowered=lowerWorkflow(program,table), askSpecs=buildAskSpecs(table,schemas)
      const check=new Map([...askSpecs].filter(([,s])=>s.typed&&s.schema).map(([,s])=>[s.schema,ajv.compile(s.schema)]))
      Object.defineProperty(result,'executable',{value:{lowered:lowered.code,worldRunCommands:new Set(commands),askSpecs,sitePhases:collectSitePhases(analysis.core),
        validate:(schema,value)=>{const validate=check.get(schema)||ajv.compile(schema);return validate(value)?[]:validate.errors.map(e=>({path:e.instancePath,message:e.message}))}}})
    }
  }
  if(cache.size>=8) cache.delete(cache.keys().next().value)
  cache.set(digest,result)
  return result
}
export function prepare(source,digest,args){
  const found=inspect(source)
  if(!found.ok||found.digest!==digest) throw Object.assign(Error('请检查并确认本次定义'),{code:'WORKFLOW_REVIEW_REQUIRED'})
  if(!args||typeof args!=='object'||Array.isArray(args)||JSON.stringify(args).length>64000) throw Object.assign(Error('参数错误'),{code:'INVALID_ARGS'})
  const values=validateWorkflowArgs(found.meta.args,args)
  if(!values.ok) throw Object.assign(Error(values.errors.join(' · ')),{code:'INVALID_ARGS'})
  return {...found.executable,args:values.args,inspection:found}
}
