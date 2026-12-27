// Codex app-server operations stay bound to the active Natsum-owned thread.
// The browser never chooses a thread id, a binary, or a raw app-server method.
export async function codexSkills(rpc,cwd){
 const result=await rpc.call('skills/list',{cwds:[cwd],forceReload:true});
 const list=new Map();
 for(const entry of result.data??[]){
  for(const item of entry.skills??[]){
   if(!item.enabled||!item.path||!item.name||/\s/.test(item.name)||list.has(item.name))continue;
   list.set(item.name,item);
  }
 }
 return list;
}

export async function codexCommands(rpc,cwd){
 const skills=await codexSkills(rpc,cwd);
 return Array.from(skills.values(),skill=>({name:'skill:'+skill.name,description:skill.shortDescription||skill.description||''}));
}

export async function codexInput(rpc,data,fresh,prompt){
 const last=data.messages.at(-1),command=/^\/skill:([^\s]+)(?:\s+([\s\S]*))?$/.exec(last.content.trim());
 const text=value=>({type:'text',text:value,text_elements:[]});
 const images=(data.nativeImages??[]).map(({mimeType,data})=>({type:'image',url:'data:'+mimeType+';base64,'+data}));
 if(!command)return [text(prompt(data,fresh)),...images];
 // 只使用本次 app-server 返回的已启用技能路径，用户输入不能指定本机路径。
 const skill=(await codexSkills(rpc,data.runtime.workspace)).get(command[1]);
 if(!skill)throw Error('当前 Codex 工作区未启用此技能');
 const content='$'+skill.name+(command[2]?' '+command[2]:'');
 const input=prompt({...data,messages:[...data.messages.slice(0,-1),{...last,content}]},fresh);
 return [text(input),{type:'skill',name:skill.name,path:skill.path},...images];
}

export function reviewTarget(text) {
  const match=/^\/review(?:\s+([\s\S]+))?$/i.exec(text.trim());
  if(!match)return null;
  const argument=(match[1]??'').trim();
  if(!argument || argument==='--uncommitted')return {type:'uncommittedChanges'};
  if(argument.startsWith('--base '))return {type:'baseBranch',branch:argument.slice(7).trim()};
  if(argument.startsWith('--commit ')){
    const [,sha,...words]=argument.split(/\s+/);
    if(!/^[\da-f]{7,64}$/i.test(sha))throw Error('请提供有效的提交 ID');
    return {type:'commit',sha,...(words.length?{title:words.join(' ')}:{})};
  }
  return {type:'custom',instructions:argument};
}

export async function steer(rpc,owner,input) {
  const {threadId,turnId,requestId}=owner;
  if(!turnId || !threadId || input.requestId!==requestId)
    return {accepted:false,reasonCode:'turn_not_active'};
  if(!input.inputId || typeof input.text!=='string' || !input.text.trim())
    return {accepted:false,reasonCode:'invalid_input'};
  const response=await rpc.call('turn/steer',{threadId,expectedTurnId:turnId,
    clientUserMessageId:input.inputId,input:[{type:'text',text:input.text,text_elements:[]}]});
  return {accepted:true,turnId:response.turnId??turnId};
}

// spawnAgent 的 completed 仅表示子线程已创建。控制权还需要子线程自身的
// turn/started，不能把父线程的 turnId 或 toolCallId 当成中止目标。
export function codexAgents(rpc,root,render){
  const agents=new Map(),turns=new Map();
  function update(taskId){
    const agent=agents.get(taskId),turn=turns.get(taskId);
    if(!agent||!turn)return;
    if(turn.status==='inProgress'){
      render(agent,'running','',{taskId,executionId:turn.id});
      return;
    }
    const state=turn.status==='completed'?'succeeded':turn.status==='interrupted'?'cancelled':'failed';
    const result=turn.error?.message??turn.items?.filter(i=>i.type==='agentMessage').map(i=>i.text).join('\n')??'';
    render(agent,state,result);
    turns.delete(taskId);
  }
  return {
    spawned(p,known){
      const item=p.item,taskId=item.receiverThreadIds?.[0];
      if(!['spawnAgent','spawn_agent'].includes(item.tool)||item.type!=='collabAgentToolCall'||
         item.status!=='completed'||item.senderThreadId!==root()||!taskId||taskId===root())return false;
      const agent={id:item.id,taskId,...known};
      agents.set(taskId,agent);
      if(turns.has(taskId))update(taskId);
      else{
        const native=item.agentsStates?.[taskId];
        const state=({completed:'succeeded',errored:'failed',notFound:'failed',shutdown:'cancelled'})[native?.status]??'running';
        render(agent,state,native?.message??'');
      }
      return true;
    },
    event(method,p){
      const taskId=p.threadId;
      if(!taskId||taskId===root())return;
      if(method==='thread/closed'){
        if(agents.has(taskId)&&turns.get(taskId)?.status==='inProgress')render(agents.get(taskId),'cancelled','');
        agents.delete(taskId);turns.delete(taskId);return;
      }
      if(!['turn/started','turn/completed'].includes(method)||!p.turn?.id)return;
      const before=turns.get(taskId);
      if(before&&method==='turn/completed'&&before.id!==p.turn.id)return;
      // 子线程可能比父线程的 item/completed 更早开始，先记下生命周期；
      // 无对应的父会话 spawn 事件，永远不能操作该线程。
      turns.set(taskId,p.turn);
      update(taskId);
    },
    async stop({taskId,executionId}){
      const turn=turns.get(taskId);
      if(!taskId||taskId===root()||!agents.has(taskId)||!executionId||executionId!==turn?.id||
         turn.status!=='inProgress'||turn.stopping)throw Error('子任务已结束或执行标识已失效');
      turn.stopping=true;
      try{await rpc.call('turn/interrupt',{threadId:taskId,turnId:executionId});return {accepted:true};}
      catch(error){turn.stopping=false;throw error;}
    },
  };
}

// A goal may drive multiple turns itself. Keep the relay and its original request
// bound until the native goal pauses, completes or fails. Never send a second prompt.
export function goalRun(rpc,threadId,finish,fail) {
  let started=false,running=false,closed=false,idle;
  const get=()=>rpc.call('thread/goal/get',{threadId});
  function close(err) {
    if(closed)return;
    closed=true;
    clearTimeout(idle);
    if(err)fail(err);else finish();
  }
  function arm(){
    clearTimeout(idle);
    if(running||closed)return;
    // Only bound an idle gap. Never time out a model call, a tool, or an approval.
    idle=setTimeout(async()=>{
      try{
        const {goal}=await get();
        if(running||closed)return;
        if(goal?.status!=='active'){close();return;}
        await rpc.call('thread/goal/set',{threadId,origin:'user',status:'paused'});
        close(Error('Codex 未启动下一轮，已暂停目标。请检查后继续。'));
      }catch(error){close(error);}
    },45000);
  }
  return {
    async start(command){
      const {action,objective,tokenBudget}=command;
      if(!['set','resume','replace'].includes(action))throw Error('目标操作无效');
      const {goal}=await rpc.call('thread/goal/set',{threadId,origin:'user',status:'active',
        ...(action!=='resume'?{objective}:{}),...(Number.isSafeInteger(tokenBudget)?{tokenBudget}:{})});
      if(!goal)throw Error('Codex 未确认目标');
      if(goal.status!=='active'&&!running)close();else arm();
      return goal;
    },
    event(method,p){
      if(closed||p.threadId!==threadId)return;
      if(method==='turn/started'){started=running=true;clearTimeout(idle);}
      if(method==='turn/completed'){
        running=false;
        if(p.turn?.status!=='completed'){close(Error(p.turn?.error?.message??'Codex 已停止'));return;}
        arm();
        void get().then(({goal})=>{if(!running&&goal?.status!=='active')close();},close);
      }
      if(started&&!running&&(method==='thread/goal/cleared'||(method==='thread/goal/updated'&&p.goal?.status!=='active')))close();
    },
    async cancel(){
      try{await rpc.call('thread/goal/set',{threadId,origin:'user',status:'paused'});}
      finally{if(!running)close(Error('Codex 目标已暂停'));}
    },
    dispose(){closed=true;clearTimeout(idle);},
  };
}
