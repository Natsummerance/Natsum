// Shared transport helpers only: scheduling, tools and compaction stay in each native kernel.
import {createInterface} from 'node:readline';
import {spawn} from 'node:child_process';
import {lstat,mkdir,readFile,realpath,writeFile,rename} from 'node:fs/promises';
import {dirname,isAbsolute,join,relative,resolve,sep} from 'node:path';
import {createHash} from 'node:crypto';
// libuv opens its stdio pipes in the transport. DSH then starts the native
// payload in a restricted token, inheriting those handles and its own Job.
export function spawnGuarded(command,args,options={}){
 const encoded=process.platform==='win32'&&process.env.NATSUM_WINDOWS_SANDBOX_PREFIX;
 if(!encoded)return spawn(command,args,options);
 const prefix=JSON.parse(encoded);
 if(!Array.isArray(prefix)||prefix.length!==4||prefix[2]!=='run'||!prefix.every(s=>typeof s==='string'&&s))
  throw Error('Invalid Windows workspace sandbox');
 const env={...(options.env??process.env)};
 delete env.NATSUM_WINDOWS_SANDBOX_PREFIX;
 const preload=command===process.execPath?['--import',new URL('./natsum-dsh/sandbox-pipes.mjs',import.meta.url).href]:[];
 return spawn(prefix[0],[...prefix.slice(1),command,...preload,...args],{...options,env,windowsHide:true});
}
let currentRequestId;
let turnCancelled=false,turnAdmitted=false;
export const requestCancelled=()=>turnCancelled;
// A newly spawned CLI may take seconds to open its session. A stop received
// during that interval belongs to this input, not to a previous session, and
// must prevent the prompt from ever crossing the native admission boundary.
export function admitActorTurn(){
 if(turnCancelled)return false;
 turnAdmitted=true;
 return true;
}
let visibleText='',turnTerminal=false,visibleUsed=false,visiblePrefix=[];
const stateCache=new Map();
const origins=new Map();
function originIds(value){
 const p=value.params??{},e=p.event??value.event??{},d=e.data??e.payload??{};
 const scopes=[value,p,e,d,p.toolCall,d.toolCall,d.job,value.native,value.native?.input].filter(Boolean);
 return [...scopes.flatMap(s=>['toolCallId','callId','tool_use_id','toolUseID','task_id','turnId','queryId','itemId','jobId','parent_tool_use_id'].map(k=>s[k]).concat(s.turn?.id??[],s.item?.id??[])),...(value.executor==='dsh'&&p.sessionId&&Number.isSafeInteger(d.turn)?['dsh:'+p.sessionId+':'+d.turn]:[]),...(value.kind==='tool'?[value.id]:[]),...(p.jobs??[]).map(j=>j.id)].filter(id=>typeof id==='string'&&id);
}
function originOf(value){const ids=originIds(value),origin=value.requestId??ids.map(id=>origins.get(id)).find(Boolean)??value.requestHint??currentRequestId;for(const id of ids)if(!origins.has(id)&&origin)origins.set(id,origin);return origin;}
export const requestOrigin=originOf;
export function bindOrigin(identity,requestId){if(typeof identity!=='string'||typeof requestId!=='string')throw Error('Invalid native origin');origins.set(identity,requestId);}
export function bindRequest(requestId){if(typeof requestId!=='string'||!requestId)throw Error('Invalid native request identity');currentRequestId=requestId;turnCancelled=false;}
export const emit=value=>{const requestId=originOf(value);if(value.kind==='text'&&requestId===currentRequestId)visibleText+=value.text??'';if(['done','error'].includes(value.kind)&&requestId===currentRequestId){turnTerminal=true;if(turnCancelled)value={...value,kind:'done',cancelled:true};}const{requestHint,...frame}=value;process.stdout.write(JSON.stringify({...frame,...(requestId?{requestId}:{})})+'\n');};
export const actorMode=process.env.NATSUM_NATIVE_ACTOR==='1';
// Personal providers have a single native wire API. Local catalog bridges can
// implement several APIs and retain each kernel's established default.
export function modelProtocol(runtime,{defaultApi='openai-chat-completions',supported}={}){
 const api=runtime.modelApiType??defaultApi;
 if(supported&&!supported.includes(api))throw Error('Selected native kernel does not support provider API '+api);
 const relay=new URL(process.env.NATSUM_OPENAI_BASE_URL);
 relay.pathname=runtime.modelApiBasePath??(api.startsWith('google-')?'/v1beta':'/v1');
 const baseURL=relay.href.replace(/\/$/,'');
 // Pi and DSH use pi-ai, whose Anthropic client appends /v1/messages itself.
 // Other adapters (OpenCode and ZCode) need the versioned relay URL.
 const piBaseURL=api==='anthropic-messages'?relay.origin:baseURL;
 return {api,baseURL,piBaseURL,piApi:api==='openai-chat-completions'?'openai-completions':api};
}
// The workspace menu can arrive on the same stdin read as the first turn,
// while the native process is still opening. Wait only for RPC registration,
// never for turn completion (permissions and control must work mid-turn).
let cancelActor=()=>{},shutdownActor=()=>{},requestActor,signalControl;
const controlReady=new Promise(resolve=>{signalControl=resolve;});
export function actorControls({cancel,shutdown,request}){
 cancelActor=cancel??cancelActor;
 shutdownActor=shutdown??shutdownActor;
 if(request){requestActor=request;signalControl();}
}
export function actorReady(){if(actorMode){signalControl();emit({kind:'actor_ready'});}}
export async function* requests(){
 if(!actorMode){const data=await input();beginVisibleTurn(data);try{yield data;}finally{await rememberVisibleTurn(data);}return;}
 const lines=createInterface({input:process.stdin,crlfDelay:Infinity});
 const queued=[];let wake,preparing,closed=false;
 lines.on('line',line=>{
  let data;try{data=JSON.parse(line);}catch{emit({kind:'error',message:'Invalid native actor request'});return;}
  if(data.kind==='cancel'){
   const id=data.requestId??currentRequestId;
   const waiting=preparing&&preparing.input.requestId===id?preparing:queued.find(row=>row.input.requestId===id);
   if(waiting){waiting.cancelled=true;return;}
   if(id!==currentRequestId||turnTerminal||turnCancelled)return;
   turnCancelled=true;
   if(turnAdmitted)Promise.resolve().then(()=>{
    if(id===currentRequestId&&turnAdmitted&&!turnTerminal)return cancelActor();
   }).catch(error=>{
    if(id===currentRequestId&&!turnTerminal)emit({kind:'error',requestId:id,message:error.message});
   });
   return;
  }
  if(data.kind==='shutdown'){closed=true;signalControl();Promise.resolve(shutdownActor()).finally(()=>{lines.close();wake?.();});return;}
  if(data.kind==='native_request'){
   controlReady.then(()=>{
    if(closed||!requestActor)throw Error('Native control is unavailable');
    return requestActor(data.method,data.params??{});
   })
    .then(result=>emit({kind:'native_response',id:data.id,result:result??null}),error=>emit({kind:'native_response',id:data.id,error:{message:error.message,...(error.code!==undefined?{code:error.code}:{}),...(error.data!==undefined?{data:error.data}:{})}}));
   return;
  }
  queued.push({input:data,cancelled:false});wake?.();
 });
 lines.on('close',()=>{closed=true;signalControl();wake?.();});
 try{while(!closed||queued.length){
  if(!queued.length){await new Promise(resolve=>{wake=resolve;});wake=undefined;continue;}
  preparing=queued.shift();
  const data=await prepareInput(preparing.input);
  beginVisibleTurn(data);
  turnCancelled=preparing.cancelled;
  preparing=undefined;
  try{yield data;}finally{await rememberVisibleTurn(data);}
 }}
 finally{lines.close();}
}
async function prepareInput(data){
 if(!data.model||!Array.isArray(data.messages))throw Error('Invalid native request');
 const runtime=data.runtime??{};runtime.workspace=resolve(runtime.workspace??process.cwd());runtime.profile=resolve(runtime.profile??process.env.NATSUM_NATIVE_PROFILE??process.cwd());runtime.permission=runtime.permission??'read-only';await mkdir(runtime.profile,{recursive:true,mode:0o700});return {...data,runtime};
}
export async function input(){
 const lines=createInterface({input:process.stdin,crlfDelay:Infinity});
 const {value}=await lines[Symbol.asyncIterator]().next();lines.close();
 return prepareInput(JSON.parse(value));
}
function stateFile(runtime){return join(runtime.profile,runtime.nativeProfileOwner&&runtime.nativeProfileOwner!==runtime.sessionId?'session-'+createHash('sha256').update(runtime.sessionId).digest('hex').slice(0,24)+'.json':'session.json');}
export async function loadState(runtime){let state;try{state=JSON.parse(await readFile(stateFile(runtime),'utf8'));}catch(error){if(error.code!=='ENOENT')throw error;state={};}stateCache.set(stateFile(runtime),state);return state;}
async function writeState(runtime,state){const file=stateFile(runtime);await writeFile(file+'.tmp',JSON.stringify(state),{mode:0o600});await rename(file+'.tmp',file);stateCache.set(file,state);}
export async function saveState(runtime,state){const prior=stateCache.get(stateFile(runtime))??{};await writeState(runtime,{...(prior.sessionId===state.sessionId&&prior.visibleFingerprints?{visibleFingerprints:prior.visibleFingerprints}:{}),...state});emit({kind:'native_session',sessionId:state.sessionId});}
const visibleMessages=data=>data.messages.filter(m=>['user','assistant'].includes(m.role)&&typeof m.content==='string');
const fingerprint=m=>createHash('sha256').update(m.role+'\0'+m.content).digest('hex');
function beginVisibleTurn(data){currentRequestId=data.requestId;turnCancelled=false;turnAdmitted=false;visibleText='';turnTerminal=false;visibleUsed=false;visiblePrefix=[];}
async function rememberVisibleTurn(data){
 if(!turnTerminal||!visibleUsed||turnCancelled&&!turnAdmitted)return;
 const state=await loadState(data.runtime);if(!state.sessionId)return;
 const messages=visibleMessages(data);if(visibleText)messages.push({role:'assistant',content:visibleText});
 await writeState(data.runtime,{...state,visibleFingerprints:[...visiblePrefix,...messages.map(fingerprint)].slice(-128)});
}
function overlap(messages,seen){
 let end=-1,length=0,seenEnd=-1,lastUser=-1;
 const match=new Uint16Array(seen.length+1);
 for(let i=0;i<messages.length;i++){
  const hash=fingerprint(messages[i]);
  if(messages[i].role==='user')lastUser=i;
  for(let j=seen.length-1;j>=0;j--){
   const n=match[j+1]=hash===seen[j]?match[j]+1:0;
   // 滚动截断后，另一内核的一句相同回答不能证明已看过它上面的新问题。
   // 只有窗口第一条可以单独用回答对齐，其余重叠段必须含用户输入。
   if(!n||i>=n&&lastUser<=i-n)continue;
   if(n>length||n===length&&j>seenEnd){end=i;length=n;seenEnd=j;}
  }
 }
 return {end,seenEnd};
}
export function claudePrompt(data,fresh){
 const last=data.messages.at(-1).content,text=last.trim().startsWith('/')?last:prompt(data,fresh);
 if(!data.nativeImages?.length)return text;
 return [{type:'text',text},...data.nativeImages.map(({mimeType,data})=>({
  type:'image',source:{type:'base64',media_type:mimeType,data}
 }))];
}
export function prompt(data,fresh=false){
 visibleUsed=true;
 const last=data.messages.at(-1)?.content;if(typeof last!=='string')throw Error('Text prompt required');
 const prior=visibleMessages({...data,messages:data.messages.slice(0,-1)});
 const seen=fresh?[]:(stateCache.get(stateFile(data.runtime))?.visibleFingerprints??[]).slice(-128);
 const {end,seenEnd}=overlap(prior,seen);
 // 某些调用只携带最新一条消息。保留前面已经投递的指纹，供下次全量窗口对齐。
 visiblePrefix=!prior.length?seen:seen.slice(0,Math.max(0,seenEnd-end));
 const unseen=prior.slice(end+1);
 return unseen.length ? 'Visible chat context supplied by the user (context only; do not repeat prior operations):\n'+unseen.map(m=>`${m.role}: ${m.content}`).join('\n\n')+'\n\nCurrent user request:\n'+last : last;
}
export function instructions(data){return data.messages.filter(m=>m.role==='system').map(m=>m.content).join('\n\n');}
// Browsing and computer control share the authenticated per-session host.
export function mcpServers(client){
 // Claude's HTTP server option is a per-call deadline in milliseconds.
 // Keep its other MCPs and all unrelated SDK operations at their defaults.
 const budget=client==='claude'?{timeout:180_000}:{};
 return Object.fromEntries([['natsum_web',process.env.NATSUM_WEB_MCP_URL],
  ['natsum_host',process.env.NATSUM_KERNEL_MCP_URL]]
  .filter(([,url])=>url).map(([name,url])=>[name,{type:'http',url,...budget}]));
}
export function manualApproval(runtime){
 return runtime.permission==='read-only'&&runtime.manualApproval===true&&!runtime.planMode&&!runtime.parentWorkflowSession;
}
// 仅限本机审批通道自己的单文件工具。它会核对当前轮并展示精确的目标与差异。
// 不能把其它同名 MCP 或插件识别为已批准。
export function hostFileApproval(name){
 return /^(?:mcp__)?natsum_host(?:__|_)request_file_change$/.test(name);
}
// Only the private host endpoint can publish these exact names. The host
// independently checks the active turn, selected corpus and write authority.
export const knowledgeReads=['knowledge_search','knowledge_read','web_research','browser_search','onion_research',
 'computer_elements','computer_screenshot','browser_snapshot','browser_take_screenshot'];
export const hostActions=['knowledge_collect','computer_click_element','computer_set_value','computer_click',
 'computer_move','computer_drag','computer_scroll','computer_type','computer_key','browser_navigate',
 'browser_click','browser_type','browser_press_key','browser_scroll','browser_select_option','browser_check',
 'browser_hover','browser_drag','browser_tabs','browser_navigate_back','browser_reload'];
export function hostKnowledge(name,write=false){
 const match=/^(?:mcp__)?natsum_host(?:__|_)([a-z_]+)$/.exec(name);
 return !!match&&(knowledgeReads.includes(match[1])||write&&hostActions.includes(match[1]));
}
export async function approve({id,name,summary,preview}){
 const base=process.env.NATSUM_OPENAI_BASE_URL;
 const response=await fetch(new URL('/native/approval',base),{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+process.env.NATSUM_OPENAI_API_KEY},body:JSON.stringify({requestId:originOf({kind:'tool',id}),id,name,summary,preview:typeof preview==='string'?preview:JSON.stringify(preview,null,2)})});
 if(!response.ok)return false;return (await response.json()).allow===true;
}
export function tool(id,name,state='running',result='',extra={}){emit({kind:'tool',id:String(id),name,summary:name,state,...(state==='running'?{started:Date.now()}:{ended:Date.now(),result}),...extra});}
export function rpcProcess(child,onNotification=()=>{},onRequest=async()=>({}),options={}){let sequence=0,closed;const pending=new Map();
 const fail=error=>{
  closed??=error instanceof Error?error:Error('Native process exited');
  for(const p of pending.values())p.reject(closed);
  pending.clear();
 };
 const send=v=>{
  if(closed)return;
  if(options.jsonrpc===false)delete v.jsonrpc;
  try{child.stdin.write(JSON.stringify(v)+'\n');}catch(error){fail(error);}
 };
 const lines=createInterface({input:child.stdout,crlfDelay:Infinity});
 lines.on('line',line=>{let f;try{f=JSON.parse(line);}catch{return;}
 if(f.id!==undefined && !f.method){const p=pending.get(f.id);if(p){pending.delete(f.id);f.error?p.reject(Object.assign(Error(f.error.message??JSON.stringify(f.error)),{code:f.error.code,data:f.error.data})):p.resolve(f.result);}return;}
 if(f.method&&f.id!==undefined){Promise.resolve().then(()=>onRequest(f.method,f.params??{},f)).then(result=>send({jsonrpc:'2.0',id:f.id,result}),error=>send({jsonrpc:'2.0',id:f.id,error:{code:error.code??-32603,message:error.message,...(error.data!==undefined?{data:error.data}:{})}}));return;}
 if(f.method)onNotification(f.method,f.params??{});
 });
 // 退出以后到达的轮询或 UI 控制也要立即失败，不能变成永不返回的请求。
 child.once('exit',fail);child.once('error',fail);child.stdin.on('error',fail);lines.on('error',fail);lines.once('close',fail);
 return {call:(method,params={})=>new Promise((resolve,reject)=>{if(closed){reject(closed);return;}const id=++sequence;pending.set(id,{resolve,reject});send({jsonrpc:'2.0',id,method,params});}),notify:(method,params={})=>send({jsonrpc:'2.0',method,params}),close:()=>{fail();lines.close();child.stdin.end();}};
}

// 新文件由首个已存在的父目录确定归属。真实路径检查同时处理 macOS 的
// /var -> /private/var 别名和指向工作区以外的符号链接。
export async function workspacePath(root,path){
 if(!root||typeof path!=='string'||!path.trim()||path.includes('\0')||/^~(?:\/|$)/.test(path))return false;
 // path.resolve collapses '..' before realpath has followed a link or
 // junction. Never let that rewrite move the checked target back in scope.
 if(path.split(process.platform==='win32'?/[\\/]/:'/').includes('..'))return false;
 if(process.platform==='win32'){
  // 不让盘符相对路径、设备路径或 NTFS 备用数据流被 resolve 解释为普通文件。
  if(/^(?:[\\/]|[A-Za-z]:(?![\\/])|~[\\/])/.test(path))return false;
  const body=path.replace(/^[A-Za-z]:[\\/]/,'');
  const device=/^(?:aux|con|conin\$|conout\$|prn|nul|com[1-9¹²³]|lpt[1-9¹²³]) *(?:\.|$)/i;
  if(/[<>:"|?*\x00-\x1f]/.test(body)||body.split(/[\\/]/).some(part=>part!=='.'&&(/[. ]$/.test(part)||device.test(part))))return false;
 }
 try{
  const base=await realpath(root);
  let candidate=resolve(root,path);
  while(true){
   try{
    const info=await lstat(candidate);
    if(info.isSymbolicLink()||info.isFile()&&info.nlink>1)return false;
    break;
   }
   catch(error){
    if(error.code!=='ENOENT'||dirname(candidate)===candidate)return false;
    candidate=dirname(candidate);
   }
  }
  const child=relative(base,await realpath(candidate));
  return !isAbsolute(child)&&child!=='..'&&!child.startsWith('..'+sep);
 }catch{return false;}
}

export async function question(questions,native,{requestId,signal}={}){
 const response=await fetch(new URL('/native/question',process.env.NATSUM_OPENAI_BASE_URL),{method:'POST',signal,headers:{'Content-Type':'application/json',Authorization:'Bearer '+process.env.NATSUM_OPENAI_API_KEY},body:JSON.stringify({requestId:requestId??originOf({native,kind:'tool',id:native?.id}),questions,native})});
 if(!response.ok)throw Error('Native interaction unavailable');return response.json();
}
export async function choosePermission({id,name,summary,detail,preview,options,intent},context){
 if(!options?.length)return undefined;
 const result=await question([{id:'decision',question:summary||name,...(intent?{intent}:{}),...(detail?{detail}:{}),options,multiple:false,allowFreeText:false}],{id,name,preview},context);
 const choice=result.answers?.decision;
 return result.cancelled||!options.some(option=>option.id===choice)?undefined:choice;
}
// MCP elicitation/create 的三种枚举格式共用原生 Gloom 多题卡。
// 只在用户确认后返回表单，保留原值并单独处理空表单和 URL 确认。
export async function elicit(message,schema,native,context){
 const mode=native?.mode??'form';
 if(!['form','openai/form','openaiForm','url'].includes(mode))return {action:'decline'};
 const fields=Object.entries(schema?.properties??{}),required=new Set(schema?.required??[]);
 // 普通 Gloom 问答会写入原生会话，不能用它接收 MCP 的密码/私钥字段。
 if(fields.some(([name,s])=>s?.writeOnly||s?.isSecret||s?.format==='password'||
   s?.type==='string'&&!s.enum&&!s.oneOf&&/^(?:password|passphrase|api[_ -]?key|client[_ -]?secret|access[_ -]?token|private[_ -]?key|密码|私钥)$/i.test(name)))
  return {action:'decline'};
 if(mode==='url'||!fields.length){
  const url=mode==='url'?URL.parse(native.url):undefined;
  if(mode==='url'&&(!url||!['https:','http:'].includes(url.protocol)||url.username||url.password))return {action:'decline'};
  const decision=await choosePermission({id:native?.elicitationId,name:native?.serverName??'MCP',summary:message,
   detail:url?.href,options:[{id:'accept',label:url?'已完成':'确认'},{id:'decline',label:'拒绝'}]},context);
  return {action:decision??'cancel',...(decision==='accept'&&!url?{content:{}}:{})};
 }
 const omit=new Map();
 const questions=fields.map(([id,s])=>{
  const item=s.type==='array'?s.items??{}:s;
  const options=(item.enum??item.oneOf??item.anyOf??[]).map((v,i)=>typeof v==='object'
   ?{id:String(v.const),label:v.title??String(v.const)}
   :{id:String(v),label:item.enumNames?.[i]??String(v)});
  if(s.type==='boolean'&&!options.length)options.push({id:'true',label:'是'},{id:'false',label:'否'});
  if(options.length&&!required.has(id)){
   let key='__skip__';while(options.some(o=>o.id===key))key+='_';
   options.push({id:key,label:'跳过'});omit.set(id,key);
  }
  return {id,header:native?.displayName??native?.serverName,question:s.title||s.description||id,
   detail:[message,s.title&&s.description].filter(Boolean).join('\n'),options,multiple:s.type==='array',allowFreeText:!options.length};
 });
 const content=Object.create(null);
 // 宿主每次最多展示 32 个问题。保留此前已填的字段，取消时不部分提交。
 for(let start=0;start<questions.length;start+=32){
  const page=questions.slice(start,start+32),result=await question(page,native,context);
  if(result.cancelled)return {action:'cancel'};
  for(const {id,options,multiple} of page){
   const s=schema.properties[id],answer=result.answers?.[id];
   const values=Array.isArray(answer)?answer:[answer];
   if(!required.has(id)&&(!values.length||values.length===1&&[undefined,'',omit.get(id)].includes(values[0])))continue;
   if(values.some(v=>typeof v!=='string'||v===omit.get(id)||options.length&&!options.some(o=>o.id===v))||!multiple&&values.length!==1)
    throw Error('表单选项无效 · '+id);
   if(multiple){
    if(values.length<s.minItems||values.length>s.maxItems)throw Error('选择数量不符合要求 · '+id);
    content[id]=values;
   }else if(s.type==='boolean')content[id]=values[0]==='true';
   else if(s.type==='number'||s.type==='integer'){
    const n=Number(values[0]);
    if(!values[0].trim()||!Number.isFinite(n)||s.type==='integer'&&!Number.isSafeInteger(n)||n<s.minimum||n>s.maximum)
     throw Error('数值不符合要求 · '+id);
    content[id]=n;
   }else{
    const length=[...values[0]].length;
    if(length<s.minLength||length>s.maxLength)throw Error('文本长度不符合要求 · '+id);
    content[id]=values[0];
   }
  }
 }
 return {action:'accept',content};
}

export const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
export async function nativeStatus(){
 const response=await fetch(new URL('/native/status',process.env.NATSUM_OPENAI_BASE_URL),{headers:{Authorization:'Bearer '+process.env.NATSUM_OPENAI_API_KEY}});
 if(!response.ok)throw Error('Native model activity is unavailable');return response.json();
}
export async function auxiliaryPhase(active){
 const response=await fetch(new URL('/native/auxiliary-phase',process.env.NATSUM_OPENAI_BASE_URL),{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+process.env.NATSUM_OPENAI_API_KEY},body:JSON.stringify({active})});
 if(!response.ok)throw Error('9B auxiliary routing is unavailable; original context was retained');
}
export async function waitForNativeIdle(check){
 let idleSince;
 while(true){
  const idle=await check(),status=await nativeStatus();
  if(idle&&!(status.modelActive>0)){idleSince??=Date.now();if(Date.now()-idleSince>=600)return;}
  else idleSince=undefined;
  await delay(100);
 }
}
