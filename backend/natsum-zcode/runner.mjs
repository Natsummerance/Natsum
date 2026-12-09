// The complete upstream ZCode Protocol runtime, not a reconstructed TurnMachine loop.
import {spawn} from 'node:child_process';
import {existsSync} from 'node:fs';
import {mkdir,writeFile,unlink} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {dirname,join,resolve} from 'node:path';
import {randomUUID} from 'node:crypto';
import {requests,actorMode,actorControls,actorReady,emit,loadState,saveState,prompt,instructions,approve,tool,rpcProcess,question,choosePermission,mcpServers as nativeMcpServers,waitForNativeIdle,auxiliaryPhase,nativeStatus} from '../native-runtime.mjs';
const cli=process.env.NATSUM_ZCODE_CLI??fileURLToPath(new URL('../../runtime/deps/zcode/zcode.cjs',import.meta.url));
let child,rpc,configFile,sessionId,finish,fail,answered=false,backgroundTimer,compactRequested=false;
let nativeAuxiliaryPhase=false,phaseTask=Promise.resolve();
function setAuxiliaryPhase(active){
 if(!process.env.NATSUM_AUX_MODEL||nativeAuxiliaryPhase===active)return phaseTask;
 nativeAuxiliaryPhase=active;
 phaseTask=phaseTask.then(()=>auxiliaryPhase(active));
 phaseTask.catch(error=>fail?.(error));return phaseTask;
}
try{
 for await(const data of requests()){
 try{
 const {runtime}=data,state=await loadState(runtime);answered=false;compactRequested=/^\/compact(?:\s|$)/.test(data.messages.at(-1).content.trim());
 const ended=new Promise((resolve,reject)=>{finish=resolve;fail=reject;});ended.catch(()=>{});
 if(!child){if(!existsSync(cli))throw Error('Native ZCode CLI is missing');
 sessionId=state.sessionId??'sess_'+randomUUID();const maximum=data.max_tokens??data.limits?.maxOutputTokens??65536;
 await mkdir(runtime.profile+'/config',{recursive:true,mode:0o700});configFile=runtime.profile+'/config/provider_config.json';
 const builtin=[process.env.NATSUM_ZCODE_BUILTIN_CONFIG,join(dirname(cli),'provider/zcode-builtin.json'),resolve(dirname(cli),'../config/provider/zcode-builtin.json')].filter(Boolean).find(existsSync);
 const config={schemaVersion:1,config:{providerConfigRules:{providerRules:[{providerId:'natsum',providerName:'Natsum',config:{group:'standard-personal',access:{type:'api-key',apiKey:process.env.NATSUM_OPENAI_API_KEY},api:{type:'openai-chat-completions',baseUrl:process.env.NATSUM_OPENAI_BASE_URL},personalModelIds:[data.model]}}]},modelConfigRules:{providerModelRules:[{providerId:'natsum',modelId:data.model,config:{enabled:true,properties:{contextWindow:data.limits?.contextWindow??262144,requiresMfjsToolSchema:false,inputFormat:{supportsText:true,supportsImage:false,supportsVideo:false,supportsAudio:false,supportsPdf:false},outputFormat:{supportsText:true},supportsToolCall:true,supportsJsonSchemaOutput:false,supportsNativeWebSearch:false,supportsMidConversationSystem:true},optionSpecs:{maxOutputTokens:{max:maximum,map:'{"max_tokens":maxOutputTokens}'},reasoningLevel:data.reasoning_effort?{values:['low','medium','high','xhigh','max'],map:'{"reasoning_effort":reasoningLevel}'}:{values:['none'],map:'{}'}}}}],manualProviderModelRules:[]},defaultModelSelection:{providerId:'natsum',modelId:data.model,options:{reasoningLevel:data.reasoning_effort??'none'}}}};
 await writeFile(configFile,JSON.stringify(config),{mode:0o600});
 await mkdir(runtime.profile+'/.zcode/cli',{recursive:true});
 await writeFile(runtime.profile+'/.zcode/cli/config.json',JSON.stringify({features:{mcp:true},mcp:{servers:Object.fromEntries(Object.entries(nativeMcpServers()).map(([name,s])=>[name,{...s,enabled:true}]))}}),{mode:0o600});
 child=spawn(process.execPath,[cli,'app-server','--cwd',runtime.workspace,'--surface','desktop'],{cwd:runtime.workspace,env:{...process.env,HOME:runtime.profile,ZCODE_DATA_BASE_DIR:runtime.profile,ZCODE_PERSONAL_PROVIDER_CONFIG_FILE:configFile,...(builtin?{ZCODE_BUILTIN_PROVIDER_CONFIG_FILE:builtin}:{}),ZCODE_STORAGE_DIR:runtime.profile+'/storage',ZCODE_SESSION_DB_PATH:runtime.profile+'/sessions.db'},stdio:['pipe','pipe','pipe']});child.stderr.on('data',chunk=>{if(process.env.NATSUM_NATIVE_DEBUG==='1')process.stderr.write(chunk);});
 const toolNames=new Map();
 rpc=rpcProcess(child,(method,p)=>{
  emit({kind:'native',executor:'zcode',method,params:p});
  const e=p.event??p,d=e.payload??e.data??{};
  if(['compact_started','compact.started'].includes(e.type))void setAuxiliaryPhase(true);
  if(['compact_failed','compact.failed','compact_completed','compact.completed'].includes(e.type))void setAuxiliaryPhase(false);
  if(method==='state.updated'&&['session_compact_failed','session_compact_cancelled','session_compacted'].includes(p.reason))void setAuxiliaryPhase(false);
  if(compactRequested&&['compact_failed','compact.failed'].includes(e.type))fail(Error(d.reason?.message??d.message??'ZCode native compaction failed'));
  if(compactRequested&&['compact_completed','compact.completed'].includes(e.type))finish();
  if(compactRequested&&method==='state.updated'&&['session_compact_failed','session_compact_cancelled'].includes(p.reason))fail(Error('ZCode native compaction failed'));
  if(compactRequested&&method==='state.updated'&&p.reason==='session_compacted')finish();
  if(e.type==='part.delta'&&['text','reasoning'].includes(d.field)){emit({kind:d.field==='reasoning'?'reasoning':'text',text:d.delta});if(d.field==='text')answered=true;}
  if(e.type==='tool.updated'){
   if(d.toolName)toolNames.set(d.toolCallId,d.toolName);
   tool(d.toolCallId,toolNames.get(d.toolCallId)??'native_tool',d.kind==='error'?'failed':d.kind==='result'?'succeeded':'running',JSON.stringify(d.result??d),{input:d.input});
  }
  if(e.type==='turn.completed'){
   if(!answered&&d.response)emit({kind:'text',text:d.response});if(d.usage)emit({kind:'usage',usage:d.usage});
   if(d.resultType==='success')finish();else fail(Error('ZCode turn '+d.resultType));
  }
  if(e.type==='turn.failed')fail(Error(d.error?.message??d.message??'ZCode turn failed'));
 },async(method,p)=>{
  if(method==='interaction/requestPermission'){
   const options=p.options??[];if(!options.length)throw Error('Native permission options are missing');
   const selected=await choosePermission({id:p.toolCallId??p.requestId,name:p.toolName??'native_tool',summary:p.reason??p.toolName,preview:p.input,options:options.map(o=>({id:o.optionId,label:o.name}))});return options.find(o=>o.optionId===selected)?.response??{decision:'deny'};
  }
  if(method==='interaction/requestUserInput'){
   const qs=p.questions??[{question:p.prompt??'请输入',header:'answer',options:[]}];
   const result=await question(qs.map((q,i)=>({id:String(i),question:q.question,options:q.options?.map(o=>({id:o.value,label:o.label,description:o.description})),multiple:q.multiSelect,allowFreeText:true})),p);
   return result.cancelled?{action:'cancel'}:{action:'accept',content:{answers:Object.fromEntries(qs.map((q,i)=>[q.question,result.answers[String(i)]]))}};
  }
  if(method==='session/requestRuntimePreferences')return {memoryEnabled:true,nativeSearchEnhancementsEnabled:true,toolSearchMode:'auto',totalTokensReminderEnabled:false,agentAlwaysBackgroundEnabled:true};
  if(method==='session/readReplyLanguage')return {replyLanguage:'zh-CN'};
  emit({kind:'native',executor:'zcode',method,params:p});throw Error('Unsupported native host request '+method);
 },{jsonrpc:false});
 child.once('exit',code=>fail(Error('ZCode exited '+code)));
 const workspace={workspacePath:runtime.workspace,workspaceKey:runtime.workspace};
 const mcpServers=Object.entries(nativeMcpServers()).map(([name,s])=>({name,...s,headers:[],alwaysLoad:true}));
 if(state.sessionId)await rpc.call('session/resume',{sessionId,workspace,mcpServers,dynamicWorkflowEnabled:true,dynamicWorkflowMode:'alwaysOn'});
 else await rpc.call('session/create',{sessionId,workspace,mcpServers,model:{providerId:'natsum',modelId:data.model,options:{reasoningLevel:data.reasoning_effort??'none'}},mode:runtime.planMode||runtime.permission==='read-only'?'plan':runtime.permission==='danger-full-access'?'yolo':'guarded',persistence:'immediate',titleGenerationEnabled:false,dynamicWorkflowEnabled:true,dynamicWorkflowMode:'alwaysOn',thoughtLevel:data.reasoning_effort??'none'});
 await rpc.call('session/setMode',{sessionId,mode:runtime.planMode||runtime.permission==='read-only'?'plan':runtime.permission==='danger-full-access'?'yolo':'guarded'});
 await saveState(runtime,{sessionId});
 await rpc.call('session/subscribe',{sessionId,deliveryKind:'desktop-continuous',includeSnapshot:false});
 actorControls({cancel:()=>rpc.call('session/stop',{sessionId}),shutdown:()=>child.kill('SIGTERM')});
 if(actorMode)backgroundTimer=setInterval(()=>{void rpc.call('session/read',{sessionId}).then(snapshot=>{const p=snapshot.projection??snapshot.state?.projection??{};const count=(p.backgroundJobs??[]).filter(j=>j.status==='running').length;emit({kind:'background',scope:'actor',active:count>0,count});}).catch(()=>{});},500);
 for(const sig of ['SIGINT','SIGTERM'])process.once(sig,()=>{void rpc.call('session/stop',{sessionId}).finally(()=>child.stdin.end());});
 }
 const compact=/^\/compact(?:\s+([\s\S]*))?$/.exec(data.messages.at(-1).content.trim());
 let auxiliaryWatch;
 const auxiliaryCompact=Boolean(compact&&process.env.NATSUM_AUX_MODEL);
 if(auxiliaryCompact)await setAuxiliaryPhase(true);
 try{
  if(auxiliaryCompact){let stopping=false;auxiliaryWatch=setInterval(async()=>{
   if(stopping)return;
   try{if((await nativeStatus()).auxiliaryFailed){stopping=true;await rpc.call('session/stop',{sessionId});fail(Error('9B auxiliary compaction failed; original context was retained'));}}
   catch(error){fail(error);}
  },100);}
  const operation=compact?rpc.call('session/compact',{sessionId,instructions:compact[1]}):
   rpc.call('session/send',{sessionId,modelSelection:{providerId:'natsum',modelId:data.model,options:{reasoningLevel:data.reasoning_effort??'none'}},content:[instructions(data),prompt(data,!state.sessionId)].filter(Boolean).join('\n\n')});
  // Native terminals release even an RPC whose acknowledgment is missing.
  operation.catch(()=>{});await Promise.race([operation,ended]);await ended;
 }finally{clearInterval(auxiliaryWatch);if(auxiliaryCompact)await setAuxiliaryPhase(false);}
 if(!actorMode)await waitForNativeIdle(async()=>{
  const snapshot=await rpc.call('session/read',{sessionId});
  const projection=snapshot.projection??snapshot.state?.projection??{};
  return !['running','waiting'].includes(projection.status)&&!(projection.backgroundJobs??[]).some(j=>j.status==='running');
 });
 emit({kind:'done'});
 }catch(error){emit({kind:'error',message:'ZCode native protocol: '+error.message});if(!actorMode){process.exitCode=1;break;}}
 actorReady();
 }
}finally{clearInterval(backgroundTimer);rpc?.close();child?.kill('SIGTERM');if(configFile)await unlink(configFile).catch(()=>{});}
