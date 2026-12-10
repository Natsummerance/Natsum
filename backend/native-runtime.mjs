// Shared transport helpers only: scheduling, tools and compaction stay in each native kernel.
import {createInterface} from 'node:readline';
import {mkdir,readFile,writeFile,rename} from 'node:fs/promises';
import {join,resolve} from 'node:path';
import {createHash} from 'node:crypto';
let currentRequestId;
let turnCancelled=false;
let visibleText='',turnTerminal=false,visibleUsed=false;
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
export const emit=value=>{const requestId=originOf(value);if(value.kind==='text'&&requestId===currentRequestId)visibleText+=value.text??'';if(['done','error'].includes(value.kind)&&requestId===currentRequestId)turnTerminal=true;if(turnCancelled&&['done','error'].includes(value.kind))value={...value,kind:'done',cancelled:true};const{requestHint,...frame}=value;process.stdout.write(JSON.stringify({...frame,...(requestId?{requestId}:{})})+'\n');};
export const actorMode=process.env.NATSUM_NATIVE_ACTOR==='1';
// Personal providers have a single native wire API. Local catalog bridges can
// implement several APIs and retain each kernel's established default.
export function modelProtocol(runtime,{defaultApi='openai-chat-completions',supported}={}){
 const api=runtime.modelApiType??defaultApi;
 if(supported&&!supported.includes(api))throw Error('Selected native kernel does not support provider API '+api);
 const relay=new URL(process.env.NATSUM_OPENAI_BASE_URL);
 relay.pathname=runtime.modelApiBasePath??(api.startsWith('google-')?'/v1beta':'/v1');
 return {api,baseURL:relay.href.replace(/\/$/,''),piApi:api==='openai-chat-completions'?'openai-completions':api};
}
let cancelActor=()=>{},shutdownActor=()=>{},requestActor=()=>{throw Error('Native control is unavailable');};
export function actorControls({cancel,shutdown,request}){cancelActor=cancel??cancelActor;shutdownActor=shutdown??shutdownActor;requestActor=request??requestActor;}
export function actorReady(){if(actorMode)emit({kind:'actor_ready'});}
export async function* requests(){
 if(!actorMode){const data=await input();beginVisibleTurn(data);try{yield data;}finally{await rememberVisibleTurn(data);}return;}
 const lines=createInterface({input:process.stdin,crlfDelay:Infinity});
 const queued=[];let wake,closed=false;
 lines.on('line',line=>{
  let data;try{data=JSON.parse(line);}catch{emit({kind:'error',message:'Invalid native actor request'});return;}
  if(data.kind==='cancel'){turnCancelled=true;Promise.resolve(cancelActor()).catch(error=>emit({kind:'error',message:error.message}));return;}
  if(data.kind==='shutdown'){closed=true;Promise.resolve(shutdownActor()).finally(()=>{lines.close();wake?.();});return;}
  if(data.kind==='native_request'){
   Promise.resolve().then(()=>requestActor(data.method,data.params??{}))
    .then(result=>emit({kind:'native_response',id:data.id,result:result??null}),error=>emit({kind:'native_response',id:data.id,error:{message:error.message,...(error.code!==undefined?{code:error.code}:{}),...(error.data!==undefined?{data:error.data}:{})}}));
   return;
  }
  queued.push(data);wake?.();
 });
 lines.on('close',()=>{closed=true;wake?.();});
 try{while(!closed||queued.length){if(!queued.length){await new Promise(resolve=>{wake=resolve;});wake=undefined;continue;}const data=await prepareInput(queued.shift());beginVisibleTurn(data);try{yield data;}finally{await rememberVisibleTurn(data);}}}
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
export async function saveState(runtime,state){const prior=stateCache.get(stateFile(runtime))??{};await writeState(runtime,{...(prior.visibleFingerprints?{visibleFingerprints:prior.visibleFingerprints}:{}),...state});emit({kind:'native_session',sessionId:state.sessionId});}
const visibleMessages=data=>data.messages.filter(m=>['user','assistant'].includes(m.role)&&typeof m.content==='string');
const fingerprint=m=>createHash('sha256').update(m.role+'\0'+m.content).digest('hex');
function beginVisibleTurn(data){currentRequestId=data.requestId;turnCancelled=false;visibleText='';turnTerminal=false;visibleUsed=false;}
async function rememberVisibleTurn(data){
 if(!turnTerminal||!visibleUsed)return;
 const state=await loadState(data.runtime);if(!state.sessionId)return;
 const messages=visibleMessages(data);if(visibleText)messages.push({role:'assistant',content:visibleText});
 await writeState(data.runtime,{...state,visibleFingerprints:messages.map(fingerprint).slice(-128)});
}
function lastSeenIndex(messages,seen){
 const hashes=messages.map(fingerprint);let end=-1,length=0,seenEnd=-1;
 // Prefer the longest known contiguous overlap; ties retain the earliest
 // position, so repeated identical replies cannot silently drop a new turn.
 for(let i=0;i<hashes.length;i++)for(let j=0;j<seen.length;j++){
  let n=0;while(i-n>=0&&j-n>=0&&hashes[i-n]===seen[j-n])n++;
  if(n>length||n===length&&n>0&&j>seenEnd){end=i;length=n;seenEnd=j;}
 }
 return end;
}
export function prompt(data,fresh=false){
 visibleUsed=true;
 const last=data.messages.at(-1)?.content;if(typeof last!=='string')throw Error('Text prompt required');
 const prior=visibleMessages({...data,messages:data.messages.slice(0,-1)});
 const seen=stateCache.get(stateFile(data.runtime))?.visibleFingerprints??[];
 const unseen=fresh?prior:prior.slice(lastSeenIndex(prior,seen)+1);
 return unseen.length ? 'Visible chat context supplied by the user (context only; do not repeat prior operations):\n'+unseen.map(m=>`${m.role}: ${m.content}`).join('\n\n')+'\n\nCurrent user request:\n'+last : last;
}
export function instructions(data){return data.messages.filter(m=>m.role==='system').map(m=>m.content).join('\n\n');}
// 内核可见的内置 MCP 通道：natsum_web 联网工具（pi/dsh 已原生化，其余内核仍经此）、
// natsum_host 内核工具、natsum_browser 浏览器控制与 natsum_computer 电脑控制
// （后两者由 backend/natsum-tools 每会话启动，native.py 注入端点）。
export function mcpServers(){return Object.fromEntries([['natsum_web',process.env.NATSUM_WEB_MCP_URL],['natsum_host',process.env.NATSUM_KERNEL_MCP_URL],['natsum_browser',process.env.NATSUM_BROWSER_MCP_URL],['natsum_computer',process.env.NATSUM_COMPUTER_MCP_URL]].filter(([,url])=>url).map(([name,url])=>[name,{type:'http',url}]));}
export async function approve({id,name,summary,preview}){
 const base=process.env.NATSUM_OPENAI_BASE_URL;
 const response=await fetch(new URL('/native/approval',base),{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+process.env.NATSUM_OPENAI_API_KEY},body:JSON.stringify({requestId:originOf({kind:'tool',id}),id,name,summary,preview:typeof preview==='string'?preview:JSON.stringify(preview,null,2)})});
 if(!response.ok)return false;return (await response.json()).allow===true;
}
export function tool(id,name,state='running',result='',extra={}){emit({kind:'tool',id:String(id),name,summary:name,state,...(state==='running'?{started:Date.now()}:{ended:Date.now(),result}),...extra});}
export function rpcProcess(child,onNotification=()=>{},onRequest=async()=>({}),options={}){let sequence=0;const pending=new Map();
 const send=v=>{if(options.jsonrpc===false)delete v.jsonrpc;child.stdin.write(JSON.stringify(v)+'\n');};
 const lines=createInterface({input:child.stdout,crlfDelay:Infinity});
 lines.on('line',line=>{let f;try{f=JSON.parse(line);}catch{return;}
 if(f.id!==undefined && !f.method){const p=pending.get(f.id);if(p){pending.delete(f.id);f.error?p.reject(Object.assign(Error(f.error.message??JSON.stringify(f.error)),{code:f.error.code,data:f.error.data})):p.resolve(f.result);}return;}
 if(f.method&&f.id!==undefined){Promise.resolve(onRequest(f.method,f.params??{},f)).then(result=>send({jsonrpc:'2.0',id:f.id,result}),error=>send({jsonrpc:'2.0',id:f.id,error:{code:error.code??-32603,message:error.message,...(error.data!==undefined?{data:error.data}:{})}}));return;}
 if(f.method)onNotification(f.method,f.params??{});
 });
 const fail=()=>{for(const p of pending.values())p.reject(Error('Native process exited'));pending.clear();};child.once('exit',fail);child.once('error',fail);
 return {call:(method,params={})=>new Promise((resolve,reject)=>{const id=++sequence;pending.set(id,{resolve,reject});send({jsonrpc:'2.0',id,method,params});}),notify:(method,params={})=>send({jsonrpc:'2.0',method,params}),close:()=>{lines.close();child.stdin.end();}};
}

export async function question(questions,native){
 const response=await fetch(new URL('/native/question',process.env.NATSUM_OPENAI_BASE_URL),{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+process.env.NATSUM_OPENAI_API_KEY},body:JSON.stringify({requestId:originOf({native,kind:'tool',id:native?.id}),questions,native})});
 if(!response.ok)throw Error('Native interaction unavailable');return response.json();
}
export async function choosePermission({id,name,summary,preview,options}){
 const result=await question([{id:'decision',question:summary??name,options:options.map(o=>({id:o.id,label:o.label})),multiple:false,allowFreeText:false}],{id,name,preview});
 return result.cancelled?undefined:result.answers.decision;
}
export async function elicit(message,schema,native){
 const properties=schema?.properties??{};
 const result=await question(Object.entries(properties).map(([id,s])=>{
  const item=s.type==='array'?s.items??{}:s;
  const options=(item.enum??item.oneOf??[]).map(v=>typeof v==='object'?{id:String(v.const),label:v.title??String(v.const)}:{id:String(v),label:String(v)});
  if(s.type==='boolean')options.push({id:'true',label:'是'},{id:'false',label:'否'});
  return {id,question:s.title??s.description??message+' · '+id,options,multiple:s.type==='array',allowFreeText:!options.length};
 }),native);
 if(result.cancelled)return {action:'cancel'};
 const content={};for(const[id,a]of Object.entries(result.answers)){const type=properties[id]?.type;content[id]=type==='boolean'?a==='true':type==='number'||type==='integer'?Number(a):a;}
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
