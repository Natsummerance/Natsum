import {observePermissionMode,sdkPermissions,windowsShell} from './permissions.mjs';
import {ClaudeToolCalls} from './tool-calls.mjs';
import {claudeGoal} from './goal.mjs';
// One official streaming Query per Natsum actor; open input retains native tasks.
import {query} from '@anthropic-ai/claude-agent-sdk';
import * as sdk from '@anthropic-ai/claude-agent-sdk';
import {fileURLToPath} from 'node:url';
import {randomUUID} from 'node:crypto';
import {modelProtocol,requests,actorControls,actorReady,admitActorTurn,emit,loadState,saveState,claudePrompt,instructions,mcpServers,tool,auxiliaryPhase} from '../native-runtime.mjs';
import {ccSwitchTarget,ccSwitchProfile} from '../native-cc-switch.mjs';
let session,pending,closed=false,wake,lastFailure,profile,previous,shell;
const inbox=[],background=new Map(),calls=new ClaudeToolCalls();
// task_id 在续跑时会被复用，run_id 才能锁定当前这次执行。
const children=new Map(),childCalls=new Set();
function childEvent(m){
 const {task_id:taskId,run_id:executionId,tool_use_id:id}=m;
 if(m.subtype==='task_started'&&m.task_type==='local_agent'&&m.subagent_type!=='main-session'&&id&&taskId&&executionId){
  const call=calls.get(id),name=call?.name;
  if(!['Task','Agent'].includes(name))return;
  const meta={...call.meta,childSessionId:taskId,summary:m.description,role:m.subagent_type};
  children.set(taskId,{executionId,id,name,meta});childCalls.add(id);
  tool(id,name,'running','',{...meta,stopControl:{taskId,executionId}});
 }else if(m.subtype==='task_notification'){
  const child=children.get(taskId);
  if(!child||child.executionId!==executionId)return;
  children.delete(taskId);
  const state=m.status==='completed'?'succeeded':m.status==='stopped'?'cancelled':'failed';
  tool(child.id,child.name,state,m.summary??'',child.meta);
 }
}
async function* messages(){while(!closed){if(!inbox.length){await new Promise(resolve=>{wake=resolve;});wake=undefined;continue;}yield inbox.shift();}}
const close=()=>{closed=true;wake?.();shell?.close();session?.close();pending?.reject(Error('Native session closed'));};
try{
 for await(const data of requests()){
  try{
   const {runtime}=data;
   if(!session){
    profile=runtime.profile;previous=await loadState(runtime);
    const goal=claudeGoal(runtime);
    // The SDK creates a resumable transcript only after receiving an input.
    previous.draft=previous.draft===true||!previous.sessionId;
    // cc-switch: the persisted provider target decides where this kernel sends model traffic.
    const cc=ccSwitchTarget('claude');
    let providerEnv={};
    if(cc.mode==='relay'){
     const base=modelProtocol(runtime,{defaultApi:'anthropic-messages',supported:['anthropic-messages']}).baseURL,key=process.env.NATSUM_OPENAI_API_KEY;
     if(!/^http:\/\/127\.0\.0\.1:\d+\/v1$/.test(base)||!key)throw Error('Invalid relay');
     providerEnv={ANTHROPIC_BASE_URL:base.slice(0,-3),ANTHROPIC_API_KEY:key};
     ccSwitchProfile('claude',profile,cc,providerEnv.ANTHROPIC_BASE_URL,key);
    }else if(cc.mode==='custom'){
     if(!/^https?:\/\//.test(cc.baseUrl))throw Error('Invalid cc-switch provider');
     providerEnv={ANTHROPIC_BASE_URL:cc.baseUrl,...(cc.apiKey?{ANTHROPIC_AUTH_TOKEN:cc.apiKey,ANTHROPIC_API_KEY:cc.apiKey}:{})};
     ccSwitchProfile('claude',profile,cc,cc.baseUrl,cc.apiKey);
    }else{
     // Built-in official: no base/key override; the CLI authenticates on its own.
     ccSwitchProfile('claude',profile,cc);
    }
    const options={pathToClaudeCodeExecutable:fileURLToPath(new URL(`./node_modules/@anthropic-ai/claude-agent-sdk-${process.platform}-${process.arch}/claude${process.platform==='win32'?'.exe':''}`,import.meta.url)),
     cwd:runtime.workspace,settingSources:['project','local'],persistSession:true,...(!previous.draft?{resume:previous.sessionId}:{sessionId:previous.sessionId=randomUUID()}),
     mcpServers:mcpServers('claude'),...sdkPermissions(runtime,data.nativeHooks),
     model:data.model,...(data.reasoning_effort?{effort:data.reasoning_effort}:{}),systemPrompt:{type:'preset',preset:'claude_code',...(instructions(data)?{append:instructions(data)}:{})},enableFileCheckpointing:true,includePartialMessages:true,
     hooks:{SessionStart:[{hooks:[goal.capture]}],PreCompact:[{hooks:[async()=>{await auxiliaryPhase(true);return {}; }]}],PostCompact:[{hooks:[async()=>{await auxiliaryPhase(false);return {}; }]}]},
     env:{...process.env,...providerEnv,CLAUDE_CONFIG_DIR:profile,CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:'1',DISABLE_AUTOUPDATER:'1',DISABLE_TELEMETRY:'1',DISABLE_ERROR_REPORTING:'1',ANTHROPIC_MODEL:data.model,ANTHROPIC_SMALL_FAST_MODEL:data.model,CLAUDE_CODE_MAX_OUTPUT_TOKENS:String(data.max_tokens??data.limits?.maxOutputTokens??65536),CLAUDE_CODE_MAX_CONTEXT_TOKENS:String(data.limits?.contextWindow??262144)},
    };
    shell=await windowsShell(options,runtime,background,childCalls);
    session=query({prompt:messages(),options});
    actorControls({cancel:()=>session.interrupt(),shutdown:close,request:async(method,params)=>{
     if(method==='natsum/goal/show')return goal.show(previous.sessionId);
     if(method==='natsum/subagent/stop'){
      const {taskId,executionId}=params,child=children.get(taskId);
      if(!child||child.executionId!==executionId||child.stopping)throw Error('子任务已结束或执行标识已失效');
      child.stopping=true;
      try{await session.stopTask(taskId);return {accepted:true};}
      catch(error){child.stopping=false;throw error;}
     }
     const queryMethods=['initializationResult','supportedCommands','supportedModels','supportedAgents','mcpServerStatus','accountInfo','reinitialize'];
     if(queryMethods.includes(method))return session[method](...(params.arguments??[]));
     const files={getSessionInfo:sdk.getSessionInfo,getSessionMessages:sdk.getSessionMessages,listSessions:sdk.listSessions,renameSession:sdk.renameSession,forkSession:sdk.forkSession,archiveSession:sdk.archiveSession,unarchiveSession:sdk.unarchiveSession};
     if(!files[method])throw Error('Unsupported Claude SDK control '+method);
     const options={...params.options,dir:runtime.workspace};
     if(method==='listSessions')return files[method](options);
     if(method==='renameSession')return files[method](params.sessionId??previous.sessionId,params.title,options);
     return files[method](params.sessionId??previous.sessionId,options);
    }});
    void(async()=>{
     try{for await(const m of session){
      observePermissionMode(runtime,m);
      goal.observe(m,pending);
      if(m.session_id&&m.session_id!==previous.sessionId){previous.sessionId=m.session_id;await saveState(runtime,{sessionId:m.session_id});}
      if(!m.parent_tool_use_id&&m.type==='stream_event'&&m.event?.type==='content_block_delta'){
       const d=m.event.delta;
       if(d.type==='text_delta'&&d.text){emit({kind:'text',text:d.text});if(pending)pending.answered=true;}
       if(d.type==='thinking_delta'&&d.thinking)emit({kind:'reasoning',text:d.thinking});
      }
      if(m.type==='system'&&m.subtype==='local_command_output'&&m.content){emit({kind:'text',text:m.content});if(pending)pending.answered=true;}
      calls.observe(m,childCalls);
      if(m.type==='system')childEvent(m);
      if(m.type==='system'&&m.subtype==='background_tasks_changed'){background.clear();for(const t of m.tasks??[])if(!t.ambient)background.set(t.task_id,t);}
      if(m.type==='system'&&m.subtype==='task_started'&&!m.ambient)background.set(m.task_id,m);
      if(m.type==='system'&&m.subtype==='task_notification')background.delete(m.task_id);
      if(m.type==='system'&&['task_started','task_notification','background_tasks_changed'].includes(m.subtype)){
       if(shell)shell.notify();
       else emit({kind:'background',scope:'actor',active:background.size>0,count:background.size});
      }
      emit({kind:'native',executor:'claude',event:m});
      if(m.type==='result'){
       const u=m.usage;if(u)emit({kind:'usage',scope:'turn',callId:m.uuid??m.session_id,usage:{prompt_tokens:u.input_tokens+(u.cache_read_input_tokens??0)+(u.cache_creation_input_tokens??0),completion_tokens:u.output_tokens,cached_tokens:u.cache_read_input_tokens}});
       if(pending){
        const turn=pending;pending=undefined;
        if(m.subtype==='success'&&!m.is_error){
         if(!turn.answered&&m.result)emit({kind:'text',text:m.result});
         turn.resolve();
        }else turn.reject(Error(m.errors?.join('; ')||m.result||m.subtype));
       }
      }
     }
     if(!closed)throw Error('Claude SDK stream ended unexpectedly');
     }catch(error){
      if(closed)return;
      lastFailure=error;
      if(pending){pending.reject(error);pending=undefined;}
      else emit({kind:'error',message:'Claude resident SDK: '+error.message});
     }
    })();
    await session.initializationResult();
    await saveState(runtime,{sessionId:previous.sessionId,draft:previous.draft});
   }
   if(lastFailure)throw lastFailure;
   if(runtime.operation==='initialize'||!admitActorTurn()){emit({kind:'done'});actorReady();continue;}
   const last=data.messages.at(-1).content;
   if(/^\/goal(?:\s|$)/.test(last.trim())&&(runtime.planMode||runtime.parentWorkflowSession))
    throw Error('请在独立的普通会话中使用目标');
   // Claude 会把 pause/resume 当作新目标覆盖原目标。
   if(/^\/goal\s+(?:pause|resume)$/i.test(last.trim()))throw Error('Claude 不支持暂停或恢复目标');
   const uuid=randomUUID(),target=/^\/goal\s+([\s\S]+)$/.exec(last.trim())?.[1];
   const ended=new Promise((resolve,reject)=>{pending={resolve,reject,uuid,objective:target==='clear'?undefined:target};});
   inbox.push({type:'user',uuid,session_id:previous.sessionId??'',parent_tool_use_id:null,message:{role:'user',content:claudePrompt(data,previous.draft||!previous.sessionId)}});wake?.();
   await ended;
   if(previous.draft){previous.draft=false;await saveState(runtime,{sessionId:previous.sessionId});}
   emit({kind:'done'});
  }catch(error){emit({kind:'error',message:'Claude resident SDK: '+error.message});}
  actorReady();
 }
}finally{close();}
