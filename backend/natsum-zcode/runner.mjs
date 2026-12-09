#!/usr/bin/env node
// Per-turn host for ZCode’s upstream TurnMachine, tool scheduler and model adapter.
import { spawn } from 'node:child_process'
import { mkdtemp, rm, mkdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import readline from 'node:readline'
import { randomUUID } from 'node:crypto'
import {toolSession,runTurn} from './tools.mjs'

const emit = (kind, fields={}) => process.stdout.write(JSON.stringify({kind,...fields})+'\n')
const script=fileURLToPath(import.meta.url)

async function supervise() {
  const dir=await mkdtemp(join(tmpdir(),'natsum-zcode-'))
  const home=join(dir,'home'), work=join(dir,'work')
  await mkdir(home); await mkdir(work)
  const env={HOME:home,TMPDIR:dir,PATH:'/usr/bin:/bin',XDG_CONFIG_HOME:join(home,'config'),
    XDG_DATA_HOME:join(home,'data'),XDG_CACHE_HOME:join(home,'cache'),XDG_STATE_HOME:join(home,'state'),
    NATSUM_OPENAI_BASE_URL:process.env.NATSUM_OPENAI_BASE_URL || '',
    NATSUM_OPENAI_API_KEY:process.env.NATSUM_OPENAI_API_KEY || '',
    NATSUM_KERNEL_MCP_URL:process.env.NATSUM_KERNEL_MCP_URL || ''}
  const sandbox='/usr/bin/sandbox-exec'
  const profile='(version 1)(allow default)(deny network-outbound)(allow network-outbound (remote tcp "localhost:*"))'
  const args=[process.execPath,script,'--worker']
  const child=(process.platform !== 'darwin' || process.env.NATSUM_PARENT_SANDBOX==='1') ? spawn(args[0],args.slice(1),{cwd:work,env,stdio:'inherit'}) :
    spawn(sandbox,['-p',profile,...args],{cwd:work,env,stdio:'inherit'})
  const handlers=new Map()
  for (const sig of ['SIGINT','SIGTERM']) {const f=()=>child.kill(sig);handlers.set(sig,f);process.on(sig,f)}
  const result=await new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',(code,signal)=>resolve(code??(signal?1:0)))})
  for(const [sig,f] of handlers)process.off(sig,f)
  await rm(dir,{recursive:true,force:true})
  process.exitCode=result
}

async function worker() {
  const lines=readline.createInterface({input:process.stdin,crlfDelay:Infinity})
  let raw
  for await (const line of lines) {raw=line;break}
  if(!raw || Buffer.byteLength(raw)>8*1024*1024) throw Error('invalid input')
  const payload=JSON.parse(raw), modelId=payload?.model, messages=payload?.messages
  if(typeof modelId!=='string'||!modelId||modelId.length>512||!Array.isArray(messages)) throw Error('invalid model or messages')
  const latest=[...messages].reverse().find(x=>x?.role==='user')
  let prompt=latest?.content
  if(Array.isArray(prompt)&&prompt.every(x=>['text','input_text'].includes(x?.type)&&typeof x.text==='string')) prompt=prompt.map(x=>x.text).join('')
  if(typeof prompt!=='string'||!prompt.trim())throw Error('user text required')
  const base=new URL(process.env.NATSUM_OPENAI_BASE_URL || '')
  if(base.protocol!=='http:'||base.hostname!=='127.0.0.1'||!base.port||base.pathname!=='/v1'||base.search||base.hash||base.username||base.password)throw Error('invalid relay address')
  const key=process.env.NATSUM_OPENAI_API_KEY
  if(!key)throw Error('missing relay key')
  const effort=payload.reasoning_effort ?? 'high'
  if(!['off','minimal','low','medium','high','xhigh','max'].includes(effort))throw Error('invalid reasoning effort')
  const limits=payload.limits??{}, max=payload.max_tokens??limits.maxOutputTokens??65536, context=limits.contextWindow??262144
  if(!Number.isInteger(max)||max<1||max>1000000||!Number.isInteger(context)||context<1||context>10000000)throw Error('invalid limits')
  const [{TurnMachineImpl,ToolScheduler},{AiSdkModelAdapter}]=await Promise.all([import('./machine.mjs'),import('./adapter.mjs')])
  const message={role:'user',content:prompt}
  let turn=TurnMachineImpl.create('sess_'+randomUUID(),1,prompt)
  turn=new TurnMachineImpl(turn.start())
  const transport=async (url,options) => {
    const target=new URL(typeof url==='string'?url:url.url)
    if(target.href!==base.href+'/chat/completions')throw Error('unexpected provider URL')
    return fetch(url,{...options,redirect:'error'})
  }
  const adapter=new AiSdkModelAdapter({env:{},transport,retry:{maxAttempts:1},modelIoFullRetentionEnabled:false})
  const specs={maxOutputTokens:{max:1000000,map:'{"max_tokens":maxOutputTokens}'},
               reasoningLevel:{values:['off','minimal','low','medium','high','xhigh','max'],map:'{"reasoning_effort":reasoningLevel}'}}
  const kernel=await toolSession(base)
  try{
  const model=adapter.createModel({providerId:'natsum',modelId,
    providerConfig:{access:{type:'api-key',apiKey:key},api:{type:'openai-chat-completions',baseUrl:base.href},enabled:true},
    modelConfig:{properties:{contextWindow:context,requiresMfjsToolSchema:false,
      inputFormat:{supportsText:true,supportsImage:false,supportsVideo:false,supportsAudio:false,supportsPdf:false},
      outputFormat:{supportsText:true},supportsToolCall:kernel.tools.length>0,supportsJsonSchemaOutput:false,
      supportsNativeWebSearch:false,supportsMidConversationSystem:true},optionSpecs:specs},
    options:{maxOutputTokens:max,reasoningLevel:effort}})
    await runTurn({turn,model,modelId,message,kernel,TurnMachineImpl,ToolScheduler,emit})
  }finally{await kernel.close()}
}

try { if(process.argv[2]==='--worker') await worker();else if(process.argv[2]==='--help')console.log('Natsum ZCode: one OpenAI request on stdin; JSONL on stdout');else await supervise() }
catch(error){emit('error',{message:'ZCode turn failed'});process.exitCode=1}
