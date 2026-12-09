// Pi owns the transcript, tool scheduling and the decision to request the next model turn.
// This transport only offers the tool descriptions supplied by the current Natsum permission scope.
import {runAgentLoop} from './upstream/packages/agent/src/agent-loop.ts'
import {AssistantMessageEventStream} from './upstream/packages/ai/src/utils/event-stream.ts'
import type {AgentLoopConfig,AgentMessage,AgentTool,StreamFn} from './upstream/packages/agent/src/types.ts'
import type {AssistantMessage,Message,Usage} from './upstream/packages/ai/src/types.ts'

type Definition={name:string;description:string;parameters:AgentTool['parameters']}
type ModelCall={id:string;name:string;arguments:string}
type Answer={text:string;thinking:string;calls:ModelCall[];usage:Record<string,number>}
type ToolReply={text:string}
type JsonLine={id:number;result?:Answer|ToolReply;error?:string}
type Send=(msg:object)=>void
type Input={payload:{model:string;messages:{role:string;content:string}[];reasoning_effort?:string};tools:Definition[]}
const readTools=new Set(['read_file','list_files','search_files'])

function channel(lines:AsyncIterator<string>,send:Send,controller:AbortController){
  let sequence=0
  const waiting=new Map<number,{resolve:(reply:Answer|ToolReply)=>void;reject:(reason:Error)=>void}>()
  const stop=()=>{
    controller.abort()
    for(const pending of waiting.values())pending.reject(Error('工作流连接已关闭'))
    waiting.clear()
  }
  void (async()=>{
    try{
      while(!controller.signal.aborted){
        const next=await lines.next()
        if(next.done)break
        const frame=JSON.parse(next.value) as JsonLine
        const pending=waiting.get(frame.id)
        if(!pending)throw Error('未知的 Pi 请求')
        waiting.delete(frame.id)
        if(frame.result)pending.resolve(frame.result)
        else pending.reject(Error(frame.error||'Pi 宿主调用失败'))
      }
    }finally{stop()}
  })().catch(()=>{})
  return {stop,request(kind:string,msg:object){
    if(controller.signal.aborted)return Promise.reject(Error('请求已取消'))
    return new Promise<Answer|ToolReply>((resolve,reject)=>{
      const id=++sequence
      waiting.set(id,{resolve,reject});send({kind,id,...msg})
    })
  }}
}

function usageOf(raw:Record<string,number>):Usage{
  return {input:raw.prompt_tokens??0,output:raw.completion_tokens??0,cacheRead:0,cacheWrite:0,
    totalTokens:raw.total_tokens??0,cost:{input:0,output:0,total:0,cacheRead:0,cacheWrite:0}}
}

function conversationUpdates(messages:Message[]){
  const updates:object[]=[]
  for(const message of messages){
    // Natsum retains the initial chat. Messages generated during this Pi loop have a real timestamp.
    if(message.timestamp===0)continue
    if(message.role==='assistant'){
      const text=message.content.filter(b=>b.type==='text').map(b=>b.text).join('')
      const thought=message.content.filter(b=>b.type==='thinking').map(b=>b.thinking).join('')
      const calls=message.content.filter(b=>b.type==='toolCall').map(b=>({id:b.id,type:'function',
        function:{name:b.name,arguments:b.argumentsError?'null':JSON.stringify(b.arguments)}}))
      updates.push({role:'assistant',content:text,...(thought?{reasoning_content:thought}:{}),...(calls.length?{tool_calls:calls}:{})})
    }else if(message.role==='toolResult'){
      updates.push({role:'tool',tool_call_id:message.toolCallId,content:message.content.filter(b=>b.type==='text').map(b=>b.text).join('\n')})
    }
  }
  return updates
}

export async function runTools(input:Input,lines:AsyncIterator<string>,send:Send) {
  const {payload}=input
  const controller=new AbortController()
  const rpc=channel(lines,send,controller)
  process.once('SIGTERM',rpc.stop)
  const tools:AgentTool[]=input.tools.map(tool=>({
    ...tool,label:tool.name,executionMode:readTools.has(tool.name)?'parallel':'sequential',
    async execute(toolCallId,_args){
      const result=await rpc.request('execute',{callId:toolCallId,name:tool.name}) as ToolReply
      return {content:[{type:'text',text:result.text}],details:{}}
    }
  }))
  const model=payload.model
  const base={api:'openai-completions' as const,provider:'omlx',model}
  const history=payload.messages.map(msg=>msg.role==='assistant'
    ? {...base,role:'assistant',content:[{type:'text',text:msg.content}],usage:usageOf({}),timestamp:0,stopReason:'stop'}
    : {...msg,timestamp:0}) as AgentMessage[]
  const prompt=history.pop()!
  const streamFn:StreamFn=(_model,context)=>{
    const stream=new AssistantMessageEventStream()
    const message:AssistantMessage={...base,role:'assistant',content:[],timestamp:Date.now(),usage:usageOf({}),stopReason:'stop'}
    void (async()=>{
      try{
        const turn=await rpc.request('model',{updates:conversationUpdates(context.messages)}) as Answer
        message.usage=usageOf(turn.usage)
        stream.push({type:'start',partial:message})
        if(turn.thinking)message.content.push({type:'thinking',thinking:turn.thinking})
        if(turn.text)message.content.push({type:'text',text:turn.text})
        for(const call of turn.calls){
          try{
            const args=JSON.parse(call.arguments)
            message.content.push({type:'toolCall',id:call.id,name:call.name,arguments:args})
          }catch{
            message.content.push({type:'toolCall',id:call.id,name:call.name,arguments:{},argumentsError:'参数不是有效 JSON'})
          }
        }
        message.stopReason=turn.calls.length?'toolUse':'stop'
        stream.push({type:'done',reason:message.stopReason,message})
      }catch(error){
        message.stopReason=controller.signal.aborted?'aborted':'error'
        message.errorMessage=error instanceof Error?error.message:'模型请求失败'
        stream.push({type:'error',reason:message.stopReason,error:message})
      }
    })()
    return stream
  }
  let failure:string|undefined
  try{
    const config={model:{id:model,api:'openai-completions',provider:'omlx'},reasoning:payload.reasoning_effort,
      convertToLlm:async (messages:AgentMessage[])=>messages} as AgentLoopConfig
    await runAgentLoop([prompt],{messages:history,tools},config,event=>{
      if(event.type==='message_end' && event.message.role==='assistant' &&
        (event.message.stopReason==='error'||event.message.stopReason==='aborted')) failure=event.message.errorMessage||'Pi 轮次中止'
    },controller.signal,streamFn)
    send(failure?{kind:'error',message:failure}:{kind:'done'})
  }finally{process.off('SIGTERM',rpc.stop);rpc.stop()}
}
