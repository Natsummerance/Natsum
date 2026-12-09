import {sdk} from '../natsum-mcp/sdk.mjs'
import {kernelUrl} from '../natsum-mcp/kernel-url.mjs'

const {Client}=sdk('client/index')
const {StreamableHTTPClientTransport}=sdk('client/streamableHttp')
const reads=new Set(['read_file','list_files','search_files'])

export async function toolSession(base){
  const url=kernelUrl()
  if(!url)return {tools:[],close:async()=>{}}
  if(url.origin!==base.origin||!url.pathname.startsWith('/kernel/'))throw Error('Invalid tool mailbox')
  const client=new Client({name:'Natsum-ZCode',version:'1.0.0'})
  const transport=new StreamableHTTPClientTransport(url,{fetch:(target,options)=>{
    if(new URL(target).href!==url.href)throw Error('Unexpected tool destination')
    return fetch(target,{...options,redirect:'error',credentials:'omit'})
  },reconnectionOptions:{maxRetries:0,initialReconnectionDelay:200,maxReconnectionDelay:200,reconnectionDelayGrowFactor:1}})
  try{
    await client.connect(transport)
    const {tools,nextCursor}=await client.listTools()
    if(nextCursor)throw Error('Incomplete tool directory')
    const names=new Set(tools.map(t=>t.name))
    return {tools:tools.map(({name,description,inputSchema})=>({name,description,inputSchema})),
      async call(call){
        if(!names.has(call.name))return {success:false,content:'此工具未获当前会话授权'}
        const reply=await client.callTool({name:call.name,arguments:call.input},undefined,{timeout:600000})
        const content=reply.content.filter(c=>c.type==='text').map(c=>c.text).join('\n')
        if(!content)throw Error('工具执行缺少模型可读结果')
        return {success:!reply.isError,content}
      },close:()=>client.close()}
  }catch(error){await client.close();throw error}
}

export async function runTurn({turn,model,modelId,message,kernel,TurnMachineImpl,ToolScheduler,emit}){
  const messages=[message],scheduler=new ToolScheduler({readOnlyTools:reads})
  while(true){
    turn=new TurnMachineImpl(turn.startModelRequest(modelId,messages))
    let text='',finish,usage
    const calls=[]
    for await(const event of model.streamText({messages,tools:kernel.tools})){
      switch(event.type){
        case 'text_delta':text+=event.text;emit('text',{text:event.text});break
        case 'reasoning_delta':emit('reasoning',{text:event.text});break
        case 'tool_call':calls.push(event.toolCall);break
        case 'provider_tool_result':throw Error('未提供远端原生工具')
        case 'error':throw Error('模型请求失败')
        case 'finish':finish=event.finishReason;usage=event.usage;break
      }
    }
    if(!['stop','tool-calls'].includes(finish))throw Error('模型轮次没有完整结束')
    turn=new TurnMachineImpl(turn.receiveModelResponse(text))
    if(!calls.length){
      if(finish!=='stop')throw Error('模型未提供完整工具调用')
      turn=new TurnMachineImpl(turn.complete(text))
      if(!turn.isComplete())throw Error('回合完成状态不一致')
      if(usage){
        const counts={}
        for(const [source,target] of [['inputTokens','prompt_tokens'],['outputTokens','completion_tokens'],['totalTokens','total_tokens']]){
          if(Number.isInteger(usage[source]))counts[target]=usage[source]
        }
        if(Object.keys(counts).length)emit('usage',{usage:counts})
      }
      emit('done')
      return
    }
    if(!kernel.call||calls.length>32||new Set(calls.map(c=>c.id)).size!==calls.length)throw Error('工具调用无效')
    const byId=new Map(calls.map(call=>[call.id,call]))
    const plan=scheduler.schedule(calls.map(call=>({toolCallId:call.id,toolName:call.name,dependsOn:[],readOnly:reads.has(call.name)})))
    turn=new TurnMachineImpl(turn.scheduleTools(calls,plan))
    turn=new TurnMachineImpl(turn.startToolExecution())
    const results=new Map()
    for(const group of plan.parallelGroups){
      const done=await Promise.all(group.map(async id=>[id,await kernel.call(byId.get(id))]))
      for(const [id,result] of done){
        turn=new TurnMachineImpl(turn.completeTool(id,result))
        results.set(id,result)
      }
    }
    turn=new TurnMachineImpl(turn.aggregateResults())
    messages.push({role:'assistant',content:text,toolCalls:calls})
    for(const call of calls){
      const result=results.get(call.id)
      messages.push({role:'tool',toolCallId:call.id,toolName:call.name,content:result.content,isError:!result.success})
    }
  }
}
