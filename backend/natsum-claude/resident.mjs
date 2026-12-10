import {nativePermission} from './permissions.mjs';
// One official streaming Query per Natsum actor; open input retains native tasks.
import {query} from '@anthropic-ai/claude-agent-sdk';
import * as sdk from '@anthropic-ai/claude-agent-sdk';
import {fileURLToPath} from 'node:url';
import {randomUUID} from 'node:crypto';
import {modelProtocol,requests,actorControls,actorReady,emit,loadState,saveState,prompt,instructions,question,choosePermission,mcpServers,tool,auxiliaryPhase} from '../native-runtime.mjs';
import {ccSwitchTarget,ccSwitchProfile} from '../native-cc-switch.mjs';
let session,pending,closed=false,wake,lastFailure,profile,previous;
const inbox=[],background=new Map(),toolNames=new Map(),toolInputs=new Map();
async function* messages(){while(!closed){if(!inbox.length){await new Promise(resolve=>{wake=resolve;});wake=undefined;continue;}yield inbox.shift();}}
const close=()=>{closed=true;wake?.();session?.close();pending?.reject(Error('Native session closed'));};
try{
 for await(const data of requests()){
  try{
   const {runtime}=data;
   if(!session){
    profile=runtime.profile;previous=await loadState(runtime);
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
    const options={pathToClaudeCodeExecutable:fileURLToPath(new URL(`./node_modules/@anthropic-ai/claude-agent-sdk-${process.platform}-${process.arch}/claude`,import.meta.url)),
     cwd:runtime.workspace,settingSources:['project','local'],persistSession:true,...(previous.sessionId?{resume:previous.sessionId}:{sessionId:previous.sessionId=randomUUID()}),
     settings:data.nativeHooks&&Object.keys(data.nativeHooks).length?{hooks:data.nativeHooks}:undefined,
     permissionMode:runtime.planMode||runtime.permission==='read-only'?'plan':runtime.permission==='danger-full-access'?'bypassPermissions':runtime.approvalPrompts?'default':'acceptEdits',allowDangerouslySkipPermissions:runtime.permission==='danger-full-access',
     canUseTool:async(name,args,context)=>{
      if(name==='AskUserQuestion'){
       const result=await question(args.questions.map((q,i)=>({id:String(i),question:q.question,options:q.options?.map(o=>({id:o.label,label:o.label,description:o.description})),multiple:q.multiSelect,allowFreeText:true})),{...args,id:context.toolUseID});
       return result.cancelled?{behavior:'deny',message:'用户取消问题'}:{behavior:'allow',updatedInput:{...args,answers:Object.fromEntries(args.questions.map((q,i)=>[q.question,Array.isArray(result.answers[String(i)])?result.answers[String(i)].join(', '):result.answers[String(i)]]))}};
      }
      return nativePermission(name,args,context,runtime);
     },
     model:data.model,...(data.reasoning_effort?{effort:data.reasoning_effort}:{}),systemPrompt:{type:'preset',preset:'claude_code',...(instructions(data)?{append:instructions(data)}:{})},mcpServers:mcpServers(),disallowedTools:['WebSearch'],enableFileCheckpointing:true,includePartialMessages:true,
     hooks:{PreCompact:[{hooks:[async()=>{await auxiliaryPhase(true);return {}; }]}],PostCompact:[{hooks:[async()=>{await auxiliaryPhase(false);return {}; }]}]},
     env:{...process.env,...providerEnv,CLAUDE_CONFIG_DIR:profile,CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:'1',DISABLE_AUTOUPDATER:'1',DISABLE_TELEMETRY:'1',DISABLE_ERROR_REPORTING:'1',ANTHROPIC_MODEL:data.model,ANTHROPIC_SMALL_FAST_MODEL:data.model,CLAUDE_CODE_MAX_OUTPUT_TOKENS:String(data.max_tokens??data.limits?.maxOutputTokens??65536),CLAUDE_CODE_MAX_CONTEXT_TOKENS:String(data.limits?.contextWindow??262144)},
    };
    session=query({prompt:messages(),options});
    actorControls({cancel:()=>session.interrupt(),shutdown:close,request:async(method,params)=>{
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
      if(m.session_id&&m.session_id!==previous.sessionId){previous.sessionId=m.session_id;await saveState(runtime,{sessionId:m.session_id});}
      if(m.type==='stream_event'&&m.event?.type==='content_block_delta'){const d=m.event.delta;if(d.type==='text_delta'&&d.text)emit({kind:'text',text:d.text});if(d.type==='thinking_delta'&&d.thinking)emit({kind:'reasoning',text:d.thinking});}
      if(m.type==='assistant')for(const b of m.message?.content??[])if(b.type==='tool_use'){toolNames.set(b.id,b.name);toolInputs.set(b.id,b.input);tool(b.id,b.name,'running','',{input:b.input});}
      if(m.type==='user')for(const b of m.message?.content??[])if(b.type==='tool_result')tool(b.tool_use_id,toolNames.get(b.tool_use_id)??'native_tool',b.is_error?'failed':'succeeded',typeof b.content==='string'?b.content:JSON.stringify(b.content),{input:toolInputs.get(b.tool_use_id)});
      if(m.type==='system'&&m.subtype==='background_tasks_changed'){background.clear();for(const t of m.tasks??[])if(!t.ambient)background.set(t.task_id,t);}
      if(m.type==='system'&&m.subtype==='task_started')background.set(m.task_id,m);
      if(m.type==='system'&&m.subtype==='task_notification')background.delete(m.task_id);
      if(m.type==='system'&&['task_started','task_notification','background_tasks_changed'].includes(m.subtype))emit({kind:'background',scope:'actor',active:background.size>0,count:background.size});
      emit({kind:'native',executor:'claude',event:m});
      if(m.type==='result'){
       const u=m.usage;if(u)emit({kind:'usage',scope:'turn',callId:m.uuid??m.session_id,usage:{prompt_tokens:u.input_tokens+(u.cache_read_input_tokens??0)+(u.cache_creation_input_tokens??0),completion_tokens:u.output_tokens,cached_tokens:u.cache_read_input_tokens}});
       if(pending){const turn=pending;pending=undefined;if(m.subtype==='success'&&!m.is_error)turn.resolve();else turn.reject(Error(m.errors?.join('; ')??m.subtype));}
      }
     }}catch(error){lastFailure=error;pending?.reject(error);pending=undefined;emit({kind:'error',message:'Claude resident SDK: '+error.message});}
    })();
    await session.initializationResult();
    await saveState(runtime,{sessionId:previous.sessionId});
   }
   if(lastFailure)throw lastFailure;
   if(runtime.operation==='initialize'){emit({kind:'done'});actorReady();continue;}
   const ended=new Promise((resolve,reject)=>{pending={resolve,reject};});
   const last=data.messages.at(-1).content;
   inbox.push({type:'user',uuid:randomUUID(),session_id:previous.sessionId??'',parent_tool_use_id:null,message:{role:'user',content:last.trim().startsWith('/')?last:prompt(data,!previous.sessionId)}});wake?.();
   await ended;emit({kind:'done'});
  }catch(error){emit({kind:'error',message:'Claude resident SDK: '+error.message});}
  actorReady();
 }
}finally{close();}
