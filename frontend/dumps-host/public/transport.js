// Browser-only Dumps transport. The parent owns all data and actions. No Host HTTP/WS fallback.
;(() => {
  const scope = 'natsum.dumps.v1'
  const post = data => window.NatsumPort.postMessage({scope,...data})
  const waiting = new Map(), nativeWaiting = new Map(), nativeFrames = new Set(), subscriptions = new Set(), unsupported = new Set()
  const ready = Promise.withResolvers()
  let view,disposed=false
  const opened = Date.now()
  const clientId = crypto.randomUUID()
  // User activation from opening a parent dialog propagates into same-origin frames. Only a local gesture can create a session.
  let gesture=0, visible=true, permissionChoice, opening=null
  for(const type of ['pointerdown','keydown','click']) addEventListener(type,event=>{
    if(event.isTrusted) gesture=Date.now()
  },true)
  addEventListener('click',e => {
    const link = e.target.closest?.('a[href]')
    if (link && !link.getAttribute('href').startsWith('#')) e.preventDefault()
  },true)
  const fail = (message,code='gateway/method-not-found') => ({ok:false,error:{code,message,details:{}}})
  const ok = value => ({ok:true,value})
  const unavailable = endpoint => {
    if (!unsupported.has(endpoint)) {
      unsupported.add(endpoint)
      bridge.onUnavailable?.()
    }
    return fail('Natsum 尚未提供 '+endpoint)
  }
  const bridge = window.NatsumDumps = {ready:ready.promise,post,getView:()=>view,request,refreshTimeline(){view={...view,projectionRevision:(view.projectionRevision||0)+1,timelineVersion:(view.timelineVersion||0)+1};for(const notify of Array.from(subscriptions)) notify()},unavailable:()=>[...unsupported].sort(),dispose(){
    disposed=true;ready.resolve()
    window.NatsumLocalMedia?.dispose?.()
    nativeTransport.dispose()
    for (const finish of nativeWaiting.values()) finish({ok:false,error:{message:'工作台已关闭'}})
    for (const finish of waiting.values()) finish(fail('工作台已关闭'))
    for (const notify of [...subscriptions]) notify()
    subscriptions.clear()
  }}
  bridge.inspectProviders=new Map()
  bridge.permissionPicker=(sessionId,value)=>{
    permissionChoice=value==='danger-full-access'?{sessionId,at:Date.now()}:undefined
  }
  bridge.onOpen=target=>{
    if(typeof target!=='string' || target===view.sessionId) return false
    // The source hook is on UiWorkspace.openSession, never on retain, hover, lookup or follow.
    if (!visible || Date.now()-gesture>5000 || opening || !view.sessions?.some(item=>item.id===target)) return true
    opening=target
    void request('session/open',[target]).then(result=>{
      if(!result.ok) bridge.post({type:'controlResult',message:result.error.message})
    }).finally(()=>{opening=null})
    return true
  }
  window.NatsumPort.addEventListener('message',e => {
    if (e.data?.scope !== scope) return
    const data = e.data
    if (data.type === 'visibility') {
      visible=!!data.active
      if(!visible){gesture=0;permissionChoice=undefined}
    }
    if (data.type === 'result') waiting.get(data.id)?.(data.result)
    if (data.type === 'nativeResult') nativeWaiting.get(data.id)?.(data.result)
    if (data.type === 'nativeFrame') for(const listener of [...nativeFrames])listener(data.frame)
    if (data.type === 'control' && bridge.manager) {
      const op=data.reset ? bridge.manager.restore() : bridge.manager.setEnabled(data.id,data.enabled)
      void op.then(result=>post({type:'controlResult',message:result.ok?'':result.error.message}))
    }
    if (data.type === 'view' && data.view?.sessionId) {
      const previous=view
      view = {...data.view,projectionRevision:(previous?.projectionRevision||0)+1,timelineVersion:previous?.timelineVersion||0}
      if(!previous || previous.sessionId!==view.sessionId)
        localStorage.setItem('dumps.sessions.current',JSON.stringify({sessionId:view.sessionId}))
      if (bridge.manager && JSON.stringify(previous?.disabledPlugins)!==JSON.stringify(view.disabledPlugins)) {
        void bridge.manager.load().then(result=>{
          if(!result.ok) bridge.post({type:'controlResult',message:result.error.message})
        })
      }
      window.NatsumLocalMedia?.update?.(view,previous)
      if(previous && previous.sessionId!==view.sessionId && visible) {
        permissionChoice=undefined
        const id=view.sessionId
        setTimeout(()=>{if(visible && id===view.sessionId) bridge.onSession?.(id)},0)
      }
      ready.resolve()
      for (const notify of Array.from(subscriptions)) notify()
    }
  })
  window.NatsumPort.start()
  function nativeRequest(method,params,signal,sessionId=view.sessionId){
    if(disposed||signal?.aborted)return Promise.reject(signal?.reason||new Error('DSH 远程连接已关闭'))
    const id=crypto.randomUUID()
    return new Promise((resolve,reject)=>{
      const abort=()=>finish({ok:false,error:{message:'操作已取消',code:'gateway/cancelled'}})
      const finish=result=>{
        nativeWaiting.delete(id);signal?.removeEventListener('abort',abort)
        if(result?.ok)resolve(result.value)
        else reject(Object.assign(new Error(result?.error?.message||'DSH 原生远程操作失败'),{code:result?.error?.code}))
      }
      nativeWaiting.set(id,finish);signal?.addEventListener('abort',abort,{once:true})
      post({type:'nativeRequest',id,method,params,sessionId})
    })
  }
  const nativeTransport=window.NatsumNativeRemoteFactory(nativeRequest,listener=>{
    nativeFrames.add(listener);return()=>nativeFrames.delete(listener)
  },{sessionId:()=>view.sessionId,fetch:window.NatsumNativeFetch?((input,init)=>window.NatsumNativeFetch(String(input),init)):undefined})
  // 原版两个启动时即订阅的插件可独立于其 Host 安装。owner 只表明权限，
  // 并不表示插件已挂载。按当前网关真实导出订阅，不伪造就绪或恢复事件。
  let exportsFor
  const exportKey=()=>view?.nativeRemote?JSON.stringify([view.sessionId,view.settingsRevision,view.disabledPlugins]):null
  function nativeExports(key) {
    if (exportsFor?.key!==key) {
      const value=nativeRequest('describe',{}).then(({methods})=>
        new Set(methods.map(({namespace,method})=>namespace+'/'+method))
      ).catch(error=>{if(exportsFor?.value===value)exportsFor=undefined;throw error})
      exportsFor={key,value}
    }
    return exportsFor.value
  }
  async function* followOptional(channel,endpoint,payload,signal,uplink){
    while (!disposed&&!signal?.aborted) {
      const key=exportKey(),watch=new AbortController()
      const stop=()=>watch.abort()
      const refresh=()=>{if(disposed||key!==exportKey())stop()}
      subscriptions.add(refresh)
      signal?.addEventListener('abort',stop,{once:true})
      try {
        const allowed=key && (await nativeExports(key)).has(endpoint)
        if(watch.signal.aborted)continue
        if(!allowed){
          await new Promise(resolve=>watch.signal.addEventListener('abort',resolve,{once:true}))
          continue
        }
        yield *nativeTransport.rpc.open(channel,endpoint,payload,watch.signal,uplink)
        if(!watch.signal.aborted)return
      } catch(error) {
        if(!watch.signal.aborted)throw error
      } finally {
        subscriptions.delete(refresh)
        signal?.removeEventListener('abort',stop)
        stop()
      }
    }
  }
  function request(action,args,signal) {
    if (disposed || signal?.aborted) return Promise.resolve(fail('已取消'))
    const id = crypto.randomUUID()
    return new Promise(resolve=>{
      const cancel = ()=>finish(fail('操作已取消或超时','gateway/cancelled'))
      const timer = setTimeout(cancel,30000)
      function finish(result) {
        waiting.delete(id)
        clearTimeout(timer)
        signal?.removeEventListener('abort',cancel)
        resolve(result)
      }
      signal?.addEventListener('abort',cancel,{once:true})
      waiting.set(id,finish)
      post({type:'request',id,action,args,sessionId:view.sessionId})
    })
  }
  // The original Dumps upload runtime accepts a custom fetch carrier before Cordis starts.
  // Restrict it to its own upload path, the current session, and browser-provided file bytes.
  window.__DUMPS_FILE_UPLOAD__ = {async fetch(path,init) {
    const url = new URL(path,document.baseURI)
    const allowed = new URL('api/session/uploadFileBinary',document.baseURI)
    if (init?.method!=='POST' || url.origin!==allowed.origin || url.pathname!==allowed.pathname ||
        !view || url.searchParams.get('sessionId')!==view.sessionId) return Response.json(fail('附件上传会话或路径无效'))
    if (url.searchParams.has('mediaType')) return Response.json(fail('此通路支持 UTF-8 文本文件，暂不支持图片'))
    const body=init.body
    if (!(body instanceof Blob)) return Response.json(fail('请选择浏览器中的文本文件'))
    if (body.size>65536) return Response.json(fail('单个文本附件上限为 64 KiB'))
    const file = new File([body],url.searchParams.get('name') || body.name || 'attachment.txt',{type:body.type})
    return Response.json(await request('files/stage',[file],init.signal))
  }}
  function summary(v){
    const last = v.turns.at(-1)
    const saved=v.sessions?.find(item=>item.id===v.sessionId)
    const title=saved?.title||v.turns[0]?.text.slice(0,70)
    return {sessionId:v.sessionId,cwd:v.root,updatedAt:saved?.updatedAt||last?.ended||last?.started||opened,
      agentAvailable:true,running:last?.state==='running',blank:!last,
      ...(title?{projections:{kind:'cached',asOfSeq:-1,values:{title,agentPreset:v.mode?.preset || "standard"}}}:{})}
  }
  function summaries(v) {
    const rows=(v.sessions||[]).filter(item=>item.id!==v.sessionId).map(item=>({
      sessionId:item.id,cwd:v.root,updatedAt:item.updatedAt,running:false,agentAvailable:false,blank:!item.turnCount,
      projections:{kind:'cached',asOfSeq:-1,values:{title:item.title}}
    }))
    rows.push(summary(v))
    return rows.sort((a,b)=>b.updatedAt-a.updatedAt)
  }
  function workspace(v) {
    const s=summary(v)
    return {workspaceId:'natsum-local',path:v.root,title:v.root.split('/').pop()||v.root,sessionIds:summaries(v).map(row=>row.sessionId),
      createdAt:new Date(v.turns[0]?.started || opened).toISOString(),updatedAt:new Date(s.updatedAt).toISOString()}
  }
  function catalog(v) {
    const providerIds = [...new Set(v.models.map(m=>m.provider))]
    return {routableProviders:providerIds, failures:[], ...(v.selection?{default:{provider:v.selection.provider,model:v.selection.id}}:{}),
      groups:providerIds.map(id=>({id,name:id,models:v.models.filter(m=>m.provider===id).map(m=>({
        id:m.id,name:m.name,...(m.efforts.length?{reasoning:{efforts:m.efforts.map(id=>({id,name:id})),defaultEffort:m.defaultEffort}}:{})
      }))}))}
  }
  const nonNegative = value => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : undefined
  // DSH TokenUsage counts are disjoint: inputTokens is uncached input only.
  // Return undefined when nothing is reported so the fold shows — instead of 0.
  function usage(t) {
    const u=t?.usage || {}
    const fresh=nonNegative(u.uncachedInputTokens) ?? (u.prompt_tokens===undefined?nonNegative(u.input_tokens):undefined)
    const input=nonNegative(u.prompt_tokens) ?? fresh ?? nonNegative(u.inputTokens)
    const out=nonNegative(u.completion_tokens) ?? nonNegative(u.output_tokens) ?? nonNegative(u.outputTokens)
    const read=nonNegative(u.prompt_tokens_details?.cached_tokens) ?? nonNegative(u.cached_tokens) ?? nonNegative(u.cache_read_input_tokens) ?? nonNegative(u.cacheReadTokens)
    const write=nonNegative(u.cache_creation_input_tokens) ?? nonNegative(u.cacheWriteTokens)
    if([input,out,read,write].every(value=>value===undefined))return
    const split=(read??0)+(write??0)
    const valid=fresh!==undefined||input===undefined||split<=input
    return {
      ...(input!==undefined?{inputTokens:fresh??(valid?input-split:input)}:{}),
      ...(out!==undefined?{outputTokens:out}:{}),
      ...(valid&&read!==undefined?{cacheReadTokens:read}:{}),
      ...(valid&&write!==undefined?{cacheWriteTokens:write}:{}),
    }
  }
  const journals=new WeakMap(),liveSteps=new WeakMap(),recordKeys=new WeakMap()
  const stepNumberOf=tool=>Number.isSafeInteger(tool.step)&&tool.step>0 ? tool.step : 0
  function boundary(text,offset,previous){
    if(!Number.isSafeInteger(offset)||offset<previous||offset>text.length)return previous
    // Offsets use JS UTF-16 units. Never split a surrogate pair.
    if(/[\uD800-\uDBFF]/.test(text[offset-1])&&/[\uDC00-\uDFFF]/.test(text[offset]))return previous
    return offset
  }
  function modelSteps(t){
    const calls=[...new Map((t.modelCalls??[]).filter(c=>c.callId).map(c=>[c.callId,c])).values()]
      .sort((a,b)=>a.startedAt-b.startedAt)
    const steps=calls.map(call=>({call,tools:[]}))
    const exact=new Map(),legacy=new Map()
    for(const step of steps)for(const id of step.call.toolCallIds??[])exact.set(id,step)
    for(const tool of t.tools??[]){
      const n=stepNumberOf(tool)
      if(!steps.length){
        if(!legacy.has(n))legacy.set(n,{tools:[]})
        legacy.get(n).tools.push(tool)
        continue
      }
      let match=exact.get(tool.id)??steps[n-1]
      if(!match){
        const time=nonNegative(tool.started)??nonNegative(tool.ended)
        // The latest completed request before dispatch is the closest
        // evidence when a kernel reports neither step nor tool-call ID.
        let latest=-Infinity
        for(const item of steps){
          const end=item.call.endedAt
          if(end<=time && end>latest){latest=end;match=item}
        }
        match??=steps.findLast(item=>item.call.startedAt<=time)??steps[0]
      }
      match.tools.push(tool)
    }
    if(!steps.length){
      for(const key of [...legacy.keys()].sort((a,b)=>(a||Infinity)-(b||Infinity)))steps.push(legacy.get(key))
    }
    let a=0,r=0
    const body=t.answer??'',thought=t.reasoning??''
    for(const step of steps){
      const before=a,reasoningBefore=r
      for(const tool of step.tools){
        a=boundary(body,tool.answerOffset,a)
        r=boundary(thought,tool.reasoningOffset,r)
      }
      step.answer=body.slice(before,a)
      step.reasoning=thought.slice(reasoningBefore,r)
    }
    // Older ledgers have no call records. Only add an answer step when
    // there really is text or reasoning left after the last tool.
    if(!steps.length || (!calls.length && (a<body.length||r<thought.length)))
      steps.push({tools:[],answer:'',reasoning:''})
    steps.at(-1).answer+=body.slice(a)
    steps.at(-1).reasoning+=thought.slice(r)
    return steps
  }
  function journal(v) {
    if (journals.has(v)) return journals.get(v)
    const records=[],keys=[]
    let turnId
    function push(time,type,data,append=false){
      // Tool results can arrive after a later step has opened. Their identity
      // survives that insertion, while a position in a rebuilt array does not.
      keys.push(JSON.stringify([turnId,type,data.callId??data.subCallId??data.message?.source?.callId??data.step]))
      records.push({type:'event',event:{seq:records.length,time:Math.round(time),type,data,...(append?{surfaceOp:'append'}:{})}})
    }
    let headerReason='initial', lastProvider, lastModel
    v.turns.forEach((t,index)=>{
      turnId=t.id
      const turn=index+1,running=t.state==='running'
      const end=nonNegative(t.ended)??t.started
      const steps=modelSteps(t)
      const role=t.workflowStep
      const stepRunId=role&&role.runId+'/'+t.id
      push(t.started,'turn/start',{turn})
      if(t.origin!=='backgroundResult')push(t.started,'user/message',{role:'user',id:t.id,source:{kind:'user',...(t.rpcId?{rpcId:t.rpcId}:{})},content:[{type:'text',text:t.text},...(t.files||[]).map(attachment=>({type:'file',attachment}))]},true)
      if(t.provider||t.model){
        if(t.provider!==lastProvider||t.model!==lastModel){lastProvider=t.provider;lastModel=t.model;headerReason='change'}
        push(t.started,'request/header',{header:{config:{provider:t.provider,model:t.model,...(t.effort?{reasoningEffort:t.effort}:{})}},reason:headerReason},false)
        headerReason='series'
      }
      if(role){
        push(t.started,'tool-workflow/run-start',{runId:stepRunId,name:role.name+' · '+role.actor})
        push(t.started,'tool-workflow/agent-start',{runId:stepRunId,seq:1,label:role.actor,phase:role.stepId,childId:v.sessionId})
      }
      let previousEnd=t.started
      for(const [position,item] of steps.entries()){
        const {call,tools,answer,reasoning}=item
        const step=position+1,isFinal=step===steps.length
        if(!call&&!tools.length&&!answer&&!reasoning&&!t.error&&!usage(t))break
        const start=nonNegative(call?.startedAt)??previousEnd
        const legacy=!call&&steps.length===1?t.usage:undefined
        const wait=nonNegative(legacy?.time_to_first_token)
        const first=nonNegative(call?.firstTokenAt)??(!call&&step===1?nonNegative(t.firstToken):undefined)
          ??(wait===undefined?undefined:start+wait*1000)
        push(start,'step/start',{turn,step})
        // A follow connection accepts exactly one opening snapshot. Do not
        // emit the tool records before their owning durable assistant entry.
        const declared=call?.toolCallIds
        const dispatched=declared?.length && declared.every(id=>tools.some(tool=>tool.id===id))
        if(running&&(call?.state==='running'||(isFinal&&!dispatched))){
          liveSteps.set(v,{turn,step,answer,first})
          return
        }
        const boundaries=tools.map(tool=>nonNegative(tool.started)??nonNegative(tool.ended)).filter(time=>time!==undefined)
        let modelEnd=nonNegative(call?.endedAt)??(nonNegative(call?.durationMs)!==undefined?start+call.durationMs:undefined)
        if(legacy){
          // Older single-call ledgers may only have provider clocks, in seconds.
          const total=nonNegative(legacy.total_time)
          const rate=nonNegative(legacy.generation_tokens_per_second)
          const output=nonNegative(legacy.completion_tokens)??nonNegative(legacy.output_tokens)
          const decode=nonNegative(legacy.generation_duration)??(rate&&output?output/rate:undefined)
          if(total!==undefined)modelEnd=Math.min(end,start+total*1000)
          else if(first!==undefined&&decode!==undefined)modelEnd=Math.min(end,first+decode*1000)
        }
        const settle=Math.max(start,modelEnd??(boundaries.length?Math.min(...boundaries):end))
        const content=[]
        if(reasoning)content.push({type:'reasoning',text:reasoning})
        if(answer||isFinal&&t.error)content.push({type:'text',text:answer||t.error})
        for(const tool of tools)content.push({type:'tool-call',id:tool.id,name:tool.name,
          arguments:tool.input!==undefined?JSON.stringify(tool.input):JSON.stringify({summary:tool.summary})})
        const reported=usage(call)??(!call&&isFinal?usage(t):undefined)
        if(content.length||reported||call?.state==='completed'||t.state==='completedSuccess'){
          const stream=[]
          if(first!==undefined&&first>=start&&first<=settle&&content.length){
            const block=content[0]
            const chunk=block.type==='tool-call'
              ?{type:'tool-call-delta',index:0,id:block.id,name:block.name,argumentsDelta:''}
              :{type:block.type+'-delta',index:0,text:[...block.text.slice(0,2)][0]}
            stream.push({type:'chunk',time:Math.round(first),chunk})
          }
          if(reported)stream.push({type:'chunk',time:Math.round(settle),chunk:{type:'usage',usage:reported}})
          stream.push({type:'chunk',time:Math.round(settle),chunk:{type:'finish',reason:{kind:tools.length?'tool-calls':'stop'}}})
          push(settle,'assistant/message',{turn,step,...(reported?{usage:reported}:{}),stream,
            message:{role:'assistant',id:t.id+'-reply-'+step,source:{kind:'model',provider:t.provider,model:t.model},content},
            ...(call?.state==='cancelled'||isFinal&&t.state==='completedInterrupted'?{interrupted:true}:{})},true)
        }
        // Append tool calls/results in real order; a concurrent agent can finish late.
        const toolEvents=[]
        for(const tool of tools){
          const callId=tool.id
          const startedAt=nonNegative(tool.started)??nonNegative(tool.ended)??settle
          const endedAt=nonNegative(tool.ended)??(tool.state==='running'?undefined:startedAt)
          toolEvents.push([startedAt,'tool/call',{callId,name:tool.name,
            arguments:tool.input!==undefined?JSON.stringify(tool.input):JSON.stringify({summary:tool.summary}),
            turn,step},false])
          if(endedAt!==undefined)toolEvents.push([endedAt,'tool/result',{turn,step,message:{
            id:callId+'-result',role:'tool',toolCallId:callId,source:{kind:'tool',callId},
            content:[{type:'text',text:tool.result||tool.state}],isError:tool.state!=='succeeded'
          },...(tool.state!=='succeeded'?{error:{name:tool.name,code:tool.state,reason:tool.result}}:{}),meta:{presentation:'raw'}},true])
          // Subagent/dispatch tree: the only mechanism the trajectory renderer knows.
          if(tool.parent&&endedAt!==undefined){
            toolEvents.push([endedAt,'tool/ptc-dispatch',{rootCallId:tool.parent,parentCallId:tool.parent,subCallId:tool.id,
              name:tool.name,arguments:tool.input!==undefined?JSON.stringify(tool.input):JSON.stringify({summary:tool.summary}),
              isError:tool.state!=='succeeded',content:[{type:'text',text:tool.result||''}],
              ...(tool.state!=='succeeded'?{error:{name:tool.name,code:tool.state,reason:tool.result}}:{})},false])
          }
        }
        toolEvents.sort((a,b)=>a[0]-b[0]).forEach(args=>push(...args))
        // The next observed request is a stable step boundary even when a
        // parallel tool reports its duration later. Keep its own clocks intact.
        const boundaryTime=nonNegative(isFinal?t.ended:steps[position+1].call?.startedAt)
        const stepEnd=Math.max(settle,boundaryTime??toolEvents.at(-1)?.[0]??settle)
        if(running&&isFinal)return
        push(stepEnd,'step/end',{turn,step})
        previousEnd=stepEnd
      }
      if(t.state==='running')return
      if(role){
        const outcome=t.state==='completedSuccess'?'completed':t.state==='completedInterrupted'?'cancelled':'failed'
        push(end,'tool-workflow/agent-end',{runId:stepRunId,seq:1,outcome})
        push(end,'tool-workflow/run-end',{runId:stepRunId,stopReason:outcome==='failed'?'error':outcome})
      }
      const reason=t.state==='completedSuccess'?{kind:'completed'}
        :t.state==='completedInterrupted'?{kind:'aborted',reason:{kind:'user'}}
        :{kind:'error',error:{message:t.error||'failed',code:'UNKNOWN'}}
      push(end,'turn/end',{turn,reason})
    })
    recordKeys.set(records,keys)
    journals.set(v,records)
    return records
  }
  function agentTeam(v) {
    if (typeof v.mode.teamEnabled!=='boolean') return undefined
    const tasks=[]
    for (const turn of v.turns) for (const child of turn.tools||[]) {
      if (child.name!=='subagent') continue
      const [fallbackRole,...rest]=String(child.summary||'').split(' · ')
      const role=child.role||fallbackRole
      const task=child.task||rest.join(' · ')||child.summary||'子任务'
      const succeeded=child.state==='succeeded', running=child.state==='running'
      let description=''
      if (!running && child.result) {
        let result
        try {result=JSON.parse(child.result)} catch {}
        const detail=[result?.answer,result?.error?.message,result?.error,child.result].find(value=>typeof value==='string'&&value.trim())
        if (detail && detail.trim()!==task.trim()) description=detail
      }
      // Dumps has no failed/cancelled task enum. Its blocked, non-ready row preserves the outcome without inflating the completed count.
      const outcome={failed:'失败',cancelled:'已取消',denied:'已拒绝'}[child.state]
      tasks.push({id:child.id,revision:running?1:2,subject:(outcome?'['+outcome+'] ':'')+task,
        description,ownerId:child.id,...(role?{ownerName:role}:{}),blockedBy:[],writeScopes:[],writeScopeWarnings:[],
        ready:false,status:succeeded?'completed':running?'in_progress':'pending'})
    }
    return {enabled:v.mode.teamEnabled,tasks}
  }
  function projections(v,seq=journal(v).length-1) {
    const selection=v.selection
    const next=selection?{provider:selection.provider,model:selection.id,...(selection.effort?{reasoningEffort:selection.effort}:{})}:null
    const model=v.models.find(m=>m.id===selection?.id && m.provider===selection?.provider)
    const last=v.turns.at(-1)
    const totals=v.turns.map(usage).filter(Boolean).reduce((sum,item)=>{
      for(const key in item) sum[key]=(sum[key]||0)+item[key]
      return sum
    },{inputTokens:0,outputTokens:0,cacheReadTokens:0,cacheWriteTokens:0})
    const tokenUsage={uncachedInputTokens:totals.inputTokens,outputTokens:totals.outputTokens,cacheReadTokens:totals.cacheReadTokens,cacheWriteTokens:totals.cacheWriteTokens}
    const ended=v.turns.filter(t=>t.ended)
    return {asOfSeq:Math.max(0,seq)+(v.projectionRevision||0),values:{timeline:window.NatsumLocalMedia?.timeline?.(v),agentPreset:v.mode?.preset || "standard",agentTeam:agentTeam(v),modelSelection:{lastUsed:last?.model && last.provider?{provider:last.provider,model:last.model,...(last.effort?{reasoningEffort:last.effort}:{})}:null,next},title:v.turns[0]?.text.slice(0,70),todos:null,
      ...(v.mode.permissions?{permissions:{options:v.mode.permissionCatalog?.options||[],...v.mode.permissions}}:{}),plan:v.mode.plan,goal:v.mode.goal||null,tokenUsage:v.metrics?.tokenUsage??tokenUsage,
      contextPressure:v.metrics?v.metrics.contextPressure:{contextWindow:model?.contextWindow,pressureTokens:last?.usage?.prompt_tokens},
      sessionStats:v.metrics?.sessionStats??{turns:v.turns.length,steps:v.turns.length,llmMs:ended.reduce((sum,t)=>sum+t.ended-t.started,0),toolMs:0,
        ttftSteps:ended.filter(t=>t.firstToken).length,ttftMs:ended.reduce((sum,t)=>sum+(t.firstToken?t.firstToken-t.started:0),0),
        decodeMs:0,decodeTokens:0}}}
  }
  function control(v){
    return {type:'baseline',value:{queues:{[v.sessionId]:[]},approvals:[],questions:[],projections:{[v.sessionId]:projections(v)}}}
  }
  // Keep the original transient/committed split. The final message is released by its matching settlement.
  function *follow(arg,v,prior,live) {
    const id=arg.address?.sessionId||arg.sessionId
    if ((id && id!==v.sessionId) || arg.address?.kind==='subagent') return
    const records=journal(v),keys=recordKeys.get(records)
    const opening=!prior || prior.sessionId!==v.sessionId
    const tail=v.turns.at(-1)
    const frame=data=>({type:'assistant-stream',frame:{...data,attemptId:live.id,revision:++live.revision}})
    const chunk=(data,time)=>frame({type:'chunk',index:live.index++,time,chunk:data})
    if(opening) {
      Object.assign(live,{id:null,index:0,revision:0,text:'',seen:new Set(keys),cursor:records.length-1})
      yield {type:'snapshot',header:{version:3,id:v.sessionId,createdAt:v.turns[0]?.started||opened,
        cwd:v.root,isSeeded:false},cursor:records.length-1,records,hasMore:false,projections:projections(v,records.length-1),
        ...(arg.assistantStream?{assistantStream:{revision:0}}:{})}
    }
    const appended=[]
    if(!opening)records.forEach((record,index)=>{
      if(live.seen.has(keys[index]))return
      live.seen.add(keys[index])
      appended.push({type:'event',event:{...record.event,seq:++live.cursor}})
    })
    const active=liveSteps.get(v)
    const settlement=live.id&&appended.find(({event})=>event.type==='assistant/message'&&
      event.data.turn===live.turn&&event.data.step===live.step)
    const text=settlement?settlement.event.data.message.content.filter(block=>block.type==='text').map(block=>block.text).join('')
      :active?.turn===live.turn&&active?.step===live.step?active?.answer:''
    if(live.id && (!text?.startsWith(live.text)||(!settlement&&tail?.state!=='running'))) {
      yield frame({type:'end',index:live.index,outcome:{kind:'abandoned'}})
      live.id=null
    }
    if(live.id && text.length>live.text.length) {
      yield chunk({type:'text-delta',index:0,text:text.slice(live.text.length)},settlement?.event.time??Date.now())
      live.text=text
    }
    for(const record of appended) {
      if(live.id&&record===settlement) {
        yield chunk({type:'block-end',index:0,block:{type:'text',text:live.text}},record.event.time)
        // Only the matching settlement carries measured usage. Assigning
        // the turn total to a transient step would count it twice.
        yield record
        yield frame({type:'end',index:live.index,outcome:{kind:'committed',eventType:'assistant/message',seq:record.event.seq}})
        live.id=null
      } else yield record
    }
    if(arg.assistantStream && !live.id && active?.answer) {
      const {turn,step,answer,first}=active
      Object.assign(live,{id:tail.id+'-step-'+step,turn,step,index:0,text:answer})
      yield frame({type:'start',startedAfterSeq:live.cursor,turn,step})
      const time=Math.round(first??Date.now())
      yield chunk({type:'block-start',index:0,blockType:'text'},time)
      yield chunk({type:'text-delta',index:0,text:answer},time)
    }
  }
  async function *watchFiles([id,path],signal) {
    // Only watch a visible, already-open workspace directory. Reuse Natsum's restricted file service.
    const absolutePath=!path||path==='.' ? view.root : path.startsWith('/') ? path : view.root+'/'+path
    let previous,first=true
    const changes=()=>new Promise(resolve=>{
      let timer
      const wake=()=>{clearTimeout(timer);signal?.removeEventListener('abort',wake);window.removeEventListener('focus',wake);resolve()}
      timer=setTimeout(wake,3500)
      signal?.addEventListener('abort',wake,{once:true})
      window.addEventListener('focus',wake,{once:true})
    })
    while(!signal?.aborted) {
      if(visible && !document.hidden && view.sessionId===id) {
        const result=await request('workspaceFiles/list',[id,path],signal)
        if (signal?.aborted) return
        const signature=result.ok?JSON.stringify(result.value.entries):null
        if(first) {first=false;yield {kind:'ready'}}
        else if (signature!==previous) yield {kind:'change',change:signature===null?{absolutePath,absent:true}:{absolutePath,version:String(Date.now())}}
        previous=signature
      }
      await changes()
    }
  }
  function *frames(endpoint,args,v,prior,live) {
    const s=summary(v)
    switch(endpoint){
      case '$events':
        if (!prior) yield {type:'ready',clientId,host:{home:v.root}}
        else {
          const previous=new Map(summaries(prior).map(item=>[item.sessionId,item]))
          for (const item of summaries(v)) {
            if(JSON.stringify(previous.get(item.sessionId))!==JSON.stringify(item))
              yield {type:'emit',event:'api-session/added',args:[item]}
            previous.delete(item.sessionId)
          }
          for(const id of previous.keys()) yield {type:'emit',event:'api-session/removed',args:[id]}
          if (summary(prior).running!==s.running) yield {type:'emit',event:'api-session/status',args:[s.sessionId,s.running]}
          if (prior.settingsRevision!==v.settingsRevision) yield {type:'emit',event:'settings/document-updated',args:[]}
          if (JSON.stringify(prior.models)!==JSON.stringify(v.models)) yield {type:'emit',event:'llm/models-updated',args:[]}
        }
        break
      case 'remoteAccess/follow': {
        const actions = [...new Set([...adapters,...actionsForView])]
        if (!prior) yield {type:'baseline',owner:false,grants:[
          {resource:{kind:'global'},actions},
          ...summaries(v).map(item=>({resource:{kind:'session',id:item.sessionId},actions})),
          {resource:{kind:'workspace',id:'natsum-local'},actions}
        ]}
        else {
          const previous=new Set(summaries(prior).map(item=>item.sessionId))
          for(const item of summaries(v)) if(!previous.delete(item.sessionId))
            yield {type:'upsert',grant:{resource:{kind:'session',id:item.sessionId},actions}}
          for(const id of previous) yield {type:'remove',resource:{kind:'session',id}}
        }
        break
      }
      case 'workspace/follow':
        if (!prior) yield {type:'baseline',value:{items:[workspace(v)],archivedSessionIds:[],pinnedSessionIds:[]}}
        else if (JSON.stringify(workspace(prior))!==JSON.stringify(workspace(v))) yield {type:'upsert',workspace:workspace(v)}
        break
      case 'session/follow': yield *follow(args[0]||{},v,prior,live);break
      case 'job/list': if (!prior) yield {type:'rows',jobs:v.jobs||[]}; break
      default: unavailable(endpoint)
    }
  }
  const actionsForView = ['session/list','session/projections','session/control','session/follow','models/catalog','goals/get',
    'workspace/follow','remoteAccess/follow','permissionPresets/catalog','pluginInventory/list','job/list','settings/describe',
    'dynamicCordisRunner/inventory','dynamicCordisRunner/syncInspectManifest','fileUploads/upload','terminal/list','terminal/create','terminal/watch','terminal/close','terminal/rename','terminal/retain','terminal/attach',
    'workspaceFiles/changes','environmentOption/state','terminal/shells','terminal/environment','agentPresets/list','settings/update','settings/patch','settings/mutate',
    ...['follow','localDiff','localText','diffBases','localCommits','refresh','revisit','extensions','changeRequestStates'].map(action=>'forgePanel/'+action),
    'pluginManager/listBundles','pluginManager/listPlugins','pluginManager/setPluginEnabled','pluginManager/setBundleEnabled',
    'readAloud/follow','readAloud/plan','readAloud/synthesize','readAloud/sample','readAloud/configure']
  const argsOf = payload => Array.isArray(payload?.args) ? payload.args : Object.values(payload?.args || {})
  const adapters = new Set(['web/listProviders','session/search','commands/execute','commands/list','skills/list','credentials/describe','session/prompt','session/cancel','session/create','session/selectModel',
    'goals/edit','goals/pause','goals/resume','goals/clear','session/setPermission','session/setPlan',
    'workspaceFiles/list','workspaceFiles/read','workspaceFiles/stat','workspaceFiles/search','agentPresets/select','agentTeams/setEnabled'])
  // 唯一 owner 仍掌管 Natsum 的运行/账号/目录；其余原生接口不经过静态业务允许表。
  const parentCalls=new Set(['session/create','session/selectModel',
    'agentPresets/list','agentPresets/select','agentTeams/setEnabled','skills/list',
    'models/catalog','models/initializeDefaultModel','llm/listProviders','llm/listConfigurableProviders','llm/discoverModels',
    'settings/describe','settings/update','settings/patch','settings/mutate','fileUploads/upload','web/listProviders','credentials/describe'])
  const nativeCall=endpoint=>view?.nativeRemote&&!parentCalls.has(endpoint)&&!endpoint.startsWith('account/')
  window.__DUMPS_TRANSPORT__={async fetch(input,init={}){
    const target=new URL(input,document.baseURI),base=new URL('api/',document.baseURI)
    if(!view?.nativeRemote||target.origin!==base.origin||!target.pathname.startsWith(base.pathname)||target.hash)
      throw Error('此原生上传通路仅连接当前 DSH 工作区的 Connection API')
    if(!window.NatsumNativeFetch)throw Error('DSH 原生字节流通道尚未就绪')
    return window.NatsumNativeFetch('api/'+target.pathname.slice(base.pathname.length)+target.search,init)
  },rpc:{
    async call(channel,endpoint,payload,signal){
      if (window.NatsumLocalMedia && (channel==='/timeline'||endpoint.startsWith('readAloud/')))
        return window.NatsumLocalMedia.call(channel,endpoint,argsOf(payload),signal,payload)
      if(channel!=='/api') return unavailable(channel+'/'+endpoint)
      // The DSH session sends only its sessionId. Pin the projected host
      // request before crossing the port, so late clicks cannot stop a new turn.
      if(endpoint==='session/cancel'){
        const [target]=argsOf(payload),turn=view?.turns?.at(-1)
        if(target?.sessionId===view?.sessionId && turn?.state==='running')
          return request(endpoint,[{...target,requestId:target.requestId??turn.id}],signal)
      }
      if(nativeCall(endpoint)){
        if(endpoint==='commands/execute'&&argsOf(payload).some(value=>typeof value==='string'&&/^\/permission\s+danger-full-access\s*$/.test(value))){
          if(permissionChoice?.sessionId!==view.sessionId||Date.now()-permissionChoice.at>2000)return fail('请在输入栏的权限菜单中选择完全访问并确认风险。')
          permissionChoice=undefined
        }
        return nativeTransport.rpc.call(channel,endpoint,payload,signal)
      }
      const args=argsOf(payload)
      if (window.NatsumModels?.endpoints.has(endpoint)) return window.NatsumModels.call(endpoint,args,view)
      if (endpoint.startsWith('forgePanel/') && window.NatsumForge) return window.NatsumForge.call(endpoint,args,signal,request)
      if (endpoint.startsWith('terminal/') && window.NatsumTerminal) return window.NatsumTerminal.call(endpoint,args,signal,request)
      if (bridge.manager && (endpoint==='pluginInventory/list'||endpoint.startsWith('pluginManager/'))) {
        const result = await bridge.manager.call(endpoint,args)
        return result ?? unavailable(endpoint)
      }
      if (endpoint==='commands/execute' && typeof args[1]==='string' && /^\/permission\s+danger-full-access\s*$/.test(args[1])) {
        if (permissionChoice?.sessionId!==view.sessionId || Date.now()-permissionChoice.at>2000) return fail('请在输入栏的权限菜单中选择完全访问并确认风险。')
        permissionChoice=undefined
        return request(endpoint,[args[0],args[1],args[2]||[],'confirmed-by-picker'],signal)
      }
      if (endpoint==='session/create' && (args[0]?.sessionId===view.sessionId || Date.now()-gesture>2500))
        return ok({sessionId:view.sessionId})
      if (endpoint.startsWith('settings/') || adapters.has(endpoint)) return request(endpoint,args,signal)
      switch(endpoint){
        case 'dynamicCordisRunner/syncInspectManifest': {
          const providers=args[0]
          if(!Array.isArray(providers)||providers.length>256 || providers.some(p=>!p||typeof p.id!=='string'||typeof p.description!=='string'||!Array.isArray(p.methods)))
            return fail('检查提供者目录格式无效')
          const next=new Map(providers.map(p=>[p.id,structuredClone(p)]))
          if(next.size!==providers.length)return fail('检查提供者标识重复')
          bridge.inspectProviders=next
          return ok(null)
        }
        case 'dynamicCordisRunner/inventory': {
          const live=bridge.dynamicInventory?.()
          if (!Array.isArray(live))return fail('动态插件目录尚未就绪')
          // Installed, static Cordis modules are tracked separately. The local mode accepts no dynamically authored packages.
          return live.length===0 ? ok(live) : fail('动态包缺少 Host 端的会话所有权记录')
        }
        case 'fileUploads/upload': {
          const [sessionId,input]=args
          if (sessionId!==view.sessionId || !input || typeof input.data!=='string' || input.data.length>87384) return fail('文本附件会话无效或超过 64 KiB')
          let binary
          try {binary=atob(input.data)} catch {return fail('附件编码无效')}
          if (binary.length>65536) return fail('单个文本附件上限为 64 KiB')
          const file=new File([Uint8Array.from(binary,ch=>ch.charCodeAt(0))],input.name || 'attachment.txt')
          return request('files/stage',[file],signal)
        }
        case 'environmentOption/state':return ok({hosts:[],selection:null,startDirectory:view.root})
        case 'session/list':return ok({items:summaries(view)})
        case 'agentPresets/list':return ok({presets:Object.entries({standard:'标准模式',ptc:'PTC 模式',minimal:'极简模式',cordis:'创造模式'}).map(([id,name])=>({id,name,trust:'system',isDefault:id==='standard'}))})
        case 'session/projections': {
          const id=args[0]?.sessionId
          // SessionManager.refreshProjections expects the tagged read result.
          // Baseline/control frames keep their original untagged representation.
          if(!id || id===view.sessionId)return ok({kind:'sequenced',...projections(view)})
          const row=view.sessions?.find(item=>item.id===id)
          return ok(row?{kind:'sequenced',asOfSeq:-1,values:{title:row.title}}:null)
        }
        case 'models/catalog':return ok(catalog(view))
        case 'goals/get':return ok(view.mode.goal||null)
        case 'permissionPresets/catalog':return view.mode.permissionCatalog ? ok(view.mode.permissionCatalog) : unavailable(endpoint)
        case 'pluginInventory/list':return bridge.inventory ? ok({managementAvailable:false,entries:bridge.inventory().map(({id,state,error})=>({
          entryId:id,moduleName:id,enabled:true,fiberPhase:state==='disposed'?null:state,...(error?{diagnostic:error}:{})
        }))}) : unavailable(endpoint)
        case 'cotTranslation/limits':
          // The local deployment has no eligible translation providers. Do not send reasoning off-device.
          unavailable('cotTranslation/translate')
          return ok({maxTextChars:0,preferences:{provider:'bing',targetLanguage:'auto'},availableProviders:[]})
        default:return unavailable(endpoint)
      }
    },
    async *open(channel,endpoint,payload,signal,uplink){
      if (window.NatsumLocalMedia && (channel==='/timeline'||endpoint.startsWith('readAloud/'))) {
        yield *window.NatsumLocalMedia.open(channel,endpoint,argsOf(payload),signal,uplink,payload)
        return
      }
      if (channel!=='/api') {unavailable(channel+'/'+endpoint);return}
      if(endpoint==='speech/follow'||endpoint==='sessionAutoResume/watch'){
        yield *followOptional(channel,endpoint,payload,signal,uplink)
        return
      }
      if(view?.nativeRemote&&!endpoint.startsWith('account/')){
        yield *nativeTransport.rpc.open(channel,endpoint,payload,signal,uplink)
        return
      }
      if (endpoint==='workspaceFiles/changes') { yield *watchFiles(argsOf(payload),signal);return }
      if (endpoint.startsWith('forgePanel/') && window.NatsumForge) {
        yield *window.NatsumForge.open(endpoint,argsOf(payload),signal,request)
        return
      }
      if (endpoint.startsWith('terminal/') && window.NatsumTerminal) {
        yield *window.NatsumTerminal.open(endpoint,argsOf(payload),signal,request,uplink)
        return
      }
      const live={id:null,index:0,revision:0,text:''}
      let prior,notify,lastProjection
      const updated=()=>notify?.()
      subscriptions.add(updated)
      signal?.addEventListener('abort',updated,{once:true})
      try {
        while (!signal?.aborted) {
          const next=view
          if (endpoint==='session/control') {
            const current=projections(next)
            if (!prior) yield control(next)
            else {
              const old=prior.sessionId===next.sessionId?lastProjection?.values||{}:{}
              const changes=Object.entries(current.values).filter(([key,val])=>val!==undefined && JSON.stringify(val)!==JSON.stringify(old[key]))
                .map(([key,val])=>({key,val}))
              if(changes.length) yield {type:'projection',sessionId:next.sessionId,seq:current.asOfSeq,changes}
            }
            lastProjection=structuredClone(current)
          } else yield *frames(endpoint,argsOf(payload),next,prior,live)
          prior=next
          if(!signal?.aborted && prior===view) await new Promise(resolve=>{notify=resolve})
        }
      } finally {
        subscriptions.delete(updated)
        signal?.removeEventListener('abort',updated)
      }
    }
  }}
  post({type:'ready'})
})()
