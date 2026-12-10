// Public Pi CLI RPC, retaining AgentSession, native tools, extensions and compaction.
import {spawn} from 'node:child_process';
import {existsSync} from 'node:fs';
import {writeFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {modelProtocol,requests,actorMode,actorControls,actorReady,emit,loadState,saveState,prompt,instructions,approve,tool,question,mcpServers} from '../native-runtime.mjs';
const candidates=[process.env.NATSUM_PI_CLI,fileURLToPath(new URL('./node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js',import.meta.url)),fileURLToPath(new URL('./node_modules/@earendil-works/pi-coding-agent/dist/cli.js',import.meta.url)),fileURLToPath(new URL('../../../../toolchains/node-tools/pi/node_modules/@earendil-works/pi-coding-agent/dist/cli.js',import.meta.url))].filter(Boolean);
let child,command,resolveEnd,rejectEnd,failure,usageSequence=0;
const toolArgs=new Map();
// Native tool names are lowercase; Gloom families match case-insensitively but the
// summary must stay a short human label, never the whole argument dump.
const toolSummary=(name,args)=>{
 let value=args;
 if(typeof value==='string'){try{value=JSON.parse(value)}catch{value=null}}
 if(value&&typeof value==='object'){
  for(const key of ['path','file_path','filePath','command','pattern','query','dir']){
   const item=value[key];
   if(typeof item==='string'&&item.trim())return item.slice(0,320);
  }
 }
 return String(name);
};
try{
 for await(const data of requests()){
 try{
 const {runtime}=data,state=await loadState(runtime),cli=candidates.find(existsSync);failure=undefined;
 const ended=new Promise((resolve,reject)=>{resolveEnd=resolve;rejectEnd=reject;});ended.catch(()=>{});
 if(!child){
 if(!cli)throw Error('Pi coding-agent CLI is unavailable; set NATSUM_PI_CLI');
 const protocol=modelProtocol(runtime,{supported:['openai-chat-completions','openai-responses','anthropic-messages','google-generative-ai']}),base=protocol.baseURL;
 const model={id:data.model,name:data.model,reasoning:!!data.reasoning_effort,thinkingLevelMap:{xhigh:'xhigh',max:'max'},input:runtime.modelConfig?.properties?.inputFormat?.supportsImage?['text','image']:['text'],contextWindow:data.limits?.contextWindow??262144,maxTokens:data.max_tokens??data.limits?.maxOutputTokens??65536,compat:{supportsReasoningEffort:true,supportsUsageInStreaming:true,maxTokensField:'max_tokens'}};
 await writeFile(runtime.profile+'/models.json',JSON.stringify({providers:{natsum:{baseUrl:base,api:protocol.piApi,apiKey:'$NATSUM_OPENAI_API_KEY',models:[model]}}}),{mode:0o600});
 const platform=process.platform==='darwin'?'darwin-arm64':'linux-x64';
 const tools=fileURLToPath(new URL('../../runtime/deps/file-tools/'+platform,import.meta.url));
 // 联网搜索去 MCP 化：web_search/web_fetch 由 pi-web 扩展经 pi.registerTool 原生注册
 // （内核原生工具，不再经过 natsum_web MCP 服务）；natsum_host 内核工具通道保留。
 await writeFile(runtime.profile+'/mcp.json',JSON.stringify({mcpServers:Object.fromEntries(Object.entries(mcpServers()).filter(([name])=>name!=='natsum_web').map(([name,s])=>[name,{url:s.url,exposure:'direct'}]))}),{mode:0o600});
 const args=[cli,'--mode','rpc','--agent-dir',runtime.profile,'--provider','natsum','--model',data.model,'--approve','--session-dir',runtime.profile+'/sessions','--extension',fileURLToPath(new URL('./permission-extension.ts',import.meta.url)),'--extension',fileURLToPath(new URL('../natsum-mcp/pi-web/extension.ts',import.meta.url))];
 if(process.env.NATSUM_AUX_MODEL||data.limits?.backendContextWindow)args.push('--extension',fileURLToPath(new URL('./compaction-extension.ts',import.meta.url)));
 if(data.reasoning_effort)args.push('--thinking',data.reasoning_effort);
 if(state.sessionFile)args.push('--session',state.sessionFile);
 if(instructions(data))args.push('--append-system-prompt',instructions(data));
 if(runtime.permission==='read-only'||runtime.planMode)args.push('--tools','read,grep,find,ls,web_search,web_fetch');
 child=spawn(process.execPath,args,{cwd:runtime.workspace,env:{...process.env,PATH:tools+':'+process.env.PATH,HOME:runtime.profile,PI_CODING_AGENT_DIR:runtime.profile,NATSUM_PERMISSION:runtime.planMode?'read-only':runtime.permission,NATSUM_WORKSPACE:runtime.workspace,NATSUM_APPROVAL_PROMPTS:runtime.approvalPrompts?'1':'0',NATSUM_MAIN_REQUEST_CONTEXT_TOKENS:String(data.limits?.backendContextWindow??data.limits?.contextWindow??262144),PI_SKIP_VERSION_CHECK:'1'},stdio:['pipe','pipe','pipe']});child.stderr.resume();
 let sequence=0,buffer='';
 const pending=new Map();
 const send=v=>child.stdin.write(JSON.stringify(v)+'\n');
 command=(type,fields={})=>new Promise((resolve,reject)=>{const id=String(++sequence);pending.set(id,{resolve,reject});send({id,type,...fields});});
 child.stdout.setEncoding('utf8');
 child.stdout.on('data',chunk=>{buffer+=chunk;let index;while((index=buffer.indexOf('\n'))>=0){const line=buffer.slice(0,index);buffer=buffer.slice(index+1);if(!line.trim())continue;let f;try{f=JSON.parse(line);}catch{continue;}
  if(f.type==='response'){const p=pending.get(f.id);if(p){pending.delete(f.id);f.success?p.resolve(f.data):p.reject(Error(f.error));}continue;}
  emit({kind:'native',executor:'pi',event:f});
  if(f.type==='message_update'){const u=f.assistantMessageEvent??{};if(u.type==='text_delta')emit({kind:'text',text:u.delta});if(u.type==='thinking_delta')emit({kind:'reasoning',text:u.delta});}
  if(f.type==='tool_execution_start'){toolArgs.set(f.toolCallId,f.args);tool(f.toolCallId,f.toolName,'running','',{input:f.args,summary:toolSummary(f.toolName,f.args)});}
  if(f.type==='tool_execution_end'){const args=toolArgs.get(f.toolCallId)??f.args;tool(f.toolCallId,f.toolName,f.isError?'failed':'succeeded',JSON.stringify(f.result),{input:args,summary:toolSummary(f.toolName,args)});}
  if(f.type==='message_end'&&f.message?.role==='assistant'){const m=f.message,u=m.usage;if(u)emit({kind:'usage',scope:'model-call',callId:m.id??'pi-call:'+String(++usageSequence),usage:{prompt_tokens:u.input+u.cacheRead+u.cacheWrite,completion_tokens:u.output,cached_tokens:u.cacheRead,total_tokens:u.totalTokens}});if(m.stopReason==='error'||m.stopReason==='aborted')failure=m.errorMessage??m.stopReason;}
  if(f.type===(actorMode?'agent_end':'agent_settled')){if(f.aborted||failure)rejectEnd(Error(failure??'Pi aborted'));else resolveEnd();}
  if(f.type==='extension_ui_request'){
   if(f.method==='confirm')void approve({id:f.id,name:f.title,summary:f.title,preview:f.message}).then(confirmed=>send({type:'extension_ui_response',id:f.id,confirmed}));
   else if(['select','input','editor'].includes(f.method))void question([{id:'answer',question:f.title??f.method,options:f.options?.map(o=>({id:o,label:o})),allowFreeText:f.method!=='select'}],f).then(result=>send({type:'extension_ui_response',id:f.id,...(result.cancelled?{cancelled:true}:{value:result.answers.answer})}));
  }
 }});
 child.once('error',rejectEnd);child.once('exit',code=>{for(const p of pending.values())p.reject(Error('Pi exited '+code));pending.clear();rejectEnd(Error('Pi exited '+code));});
 actorControls({cancel:()=>command('abort'),shutdown:()=>child.stdin.end(),request:(method,params)=>{
  if(['prompt','steer','follow_up','compact'].includes(method))throw Error('Use the owned native turn API for this operation');
  return command(method,params);
 }});
 for(const sig of ['SIGTERM','SIGINT'])process.once(sig,()=>{void command('abort').finally(()=>child.stdin.end());});
 }
 const native=await command('get_state');await saveState(runtime,{sessionId:native.sessionId,sessionFile:native.sessionFile});
 if(runtime.operation==='initialize'){emit({kind:'done'});actorReady();continue;}
 const compact=/^\/compact(?:\s+([\s\S]*))?$/.exec(data.messages.at(-1).content.trim());
 if(compact){const result=await command('compact',{customInstructions:compact[1]});emit({kind:'native',executor:'pi',operation:'compact',result});emit({kind:'text',text:'Pi 原生上下文压缩已完成。'});}
 else {
 const result=await command('prompt',{message:prompt(data,!state.sessionFile)});
 if(result?.disposition!=='handled')await ended;
 }
 const final=await command('get_state');await saveState(runtime,{sessionId:final.sessionId,sessionFile:final.sessionFile});emit({kind:'done'});if(!actorMode)child.stdin.end();
 }catch(error){emit({kind:'error',message:'Pi RPC: '+error.message});if(!actorMode){process.exitCode=1;break;}}
 actorReady();
 }
}finally{child?.stdin.end();child?.kill('SIGTERM');}
