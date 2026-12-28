import {createServer} from 'node:net';
import {randomUUID} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {mkdir} from 'node:fs/promises';
import {join,resolve} from 'node:path';
import {windowsCommand} from '../natsum-dsh/windows-command.mjs';
import {hostFileApproval,manualApproval} from '../native-runtime.mjs';
import {emit,rpcProcess,question,choosePermission,elicit,workspacePath} from '../native-runtime.mjs';

// ACP and the native goal plugin both need the resolved file, including
// symlinked parents of a new file. The display title may be abbreviated.
export async function workspaceEdit(root,input,locations=[]){
 const paths=new Set([input?.filePath,input?.file_path,input?.path,...locations].filter(path=>path!=null));
 if(!paths.size)return false;
 for(const path of paths)if(!await workspacePath(root,path))return false;
 return true;
}

// OpenCode's Plan agent can edit only its own private documents. Its
// external_directory and edit checks are separate prompts for the same file.
// Grant the private directory only; the actual edit still checks every path.
export async function planDirectory(runtime){
 if(!runtime.planMode)return;
 const root=join(runtime.profile,'.opencode','plan');
 if(!await workspacePath(runtime.profile,root))throw Error('OpenCode 计划目录超出当前配置目录');
 await mkdir(root,{recursive:true,mode:0o700});
 return root;
}

export async function permittedEdit(runtime,input,locations){
 if(!runtime.planMode&&runtime.permission==='danger-full-access')return true;
 const root=runtime.planMode?join(runtime.profile,'.opencode','plan'):
  runtime.permission==='workspace-write'||manualApproval(runtime)?runtime.workspace:null;
 if(!root)return false;
 if(runtime.planMode&&!await workspacePath(runtime.profile,root))return false;
 return workspaceEdit(root,input,locations);
}

// /goal 运行时 OpenCode 的插件表单是原始 Form.Info，尚未经过 ACP 的
// q0_custom 编码。把值直接交给原生 session.form.reply 校验。
async function formAnswer(form){
 const answer=Object.create(null);
 for(const f of form.fields){
  if(f.hidden)continue;
  if(f.when?.length&&!f.when.every(({key,op,value})=>{
   if(!Object.hasOwn(answer,key))return false;
   const match=Array.isArray(answer[key])?answer[key].includes(value):answer[key]===value;
   return op==='eq'?match:!match;
  }))continue;
  if(f.type==='external')return null;
  const sensitive=/password|passphrase|secret|token|api[_ -]?key|credential|private[_ -]?key/i.test([f.key,f.title,f.description].join(' '));
  if(sensitive&&!f.options?.length)return null;
  if(f.options?.length){
   const options=f.options.map(o=>({id:o.value,label:o.label,description:o.description}));
   const multiple=f.type==='multiselect',allowFreeText=!!f.custom&&!sensitive;
   const result=await question([{id:f.key,header:f.title,question:f.description||f.title||form.title,
    options,multiple,allowFreeText}],form);
   if(result.cancelled)return null;
   const value=result.answers?.[f.key],values=Array.isArray(value)?value:[value];
   if(values.some(v=>typeof v!=='string'||!allowFreeText&&!options.some(o=>o.id===v)))return null;
   answer[f.key]=multiple?values:values[0];
  }else{
   const result=await elicit(form.title,{properties:{[f.key]:f},required:f.required?[f.key]:[]},form);
   if(result.action!=='accept')return null;
   Object.assign(answer,result.content);
  }
 }
 return answer;
}

// Delta 只在流上出现，Ended 才是 OpenCode 写入账本的完整正文。
// 保留实时流，按消息、片段和子会话补齐缺失的末尾，完整流不能重复显示。
export function commandText(stream,type,d){
 const key=JSON.stringify([d.sessionID,d.assistantMessageID,d.ordinal,type.split('.')[1]]);
 const received=stream.get(key)??'';
 if(type.endsWith('.delta')){
  stream.set(key,received+d.delta);
  return d.delta;
 }
 stream.delete(key);
 if(!d.text||received===d.text)return '';
 if(d.text.startsWith(received))return d.text.slice(received.length);
 // 有些供应商在终态去除首尾空白，避免把整段已经展示的文字再显示一遍。
 const prefix=received.trimStart();
 return prefix&&d.text.startsWith(prefix)?d.text.slice(prefix.length):'';
}

export async function createGoalBridge(runtime,localRead,update,windows=false){
 const secret=randomUUID(),clients=new Set(),tools=new Map();
 const commands=new Map();
 const shellEnabled=windows&&!runtime.planMode&&!runtime.parentWorkflowSession&&
  (runtime.permission==='workspace-write'||manualApproval(runtime));
 let sessionID,bridge,driver,closed=false;
 const ready=Promise.withResolvers();ready.promise.catch(()=>{});
 function event(type,d){
  if(type==='natsum.shell.cancel'){commands.get(d.id)?.abort();return;}
  if(!driver)return;
  if(/^session\.(text|reasoning)\.(delta|ended)$/.test(type)){
   const delta=commandText(driver.stream,type,d);
   if(!delta)return;
   type=type.replace(/\.ended$/,'.delta');
   d={...d,delta};
  }
  const child=d.sessionID!==sessionID;
  if(child){
   const status=({'session.created':'created','session.execution.started':'running','session.execution.succeeded':'completed',
    'session.execution.failed':'failed','session.execution.interrupted':'interrupted'})[type];
   const params={rootSessionId:sessionID,childSessionId:d.sessionID,title:d.title};
   if(status)update('opencode/session/child_update',{...params,type:'status',status,error:d.error});
   else if(type==='session.text.delta')update('opencode/session/child_update',{...params,type:'update',
    update:{sessionUpdate:'agent_message_chunk',content:{type:'text',text:d.delta}}});
   return;
  }
  if(type==='rpc.opencode.goal.changed'){
   const {boot,...state}=d.goal??{};
   update('session/update',{sessionId:sessionID,update:{sessionUpdate:'session_info_update',
    _meta:{'opencode/goal':d.goal?state:null}}});
   driver.active=d.goal?.status==='active';
   if(!driver.active&&!driver.running)driver.resolve();
   return;
  }
  if(type==='session.execution.started'){driver.running=driver.started=true;return;}
  if(type.startsWith('session.execution.')){
   driver.running=false;
   if(type==='session.execution.failed')driver.reject(Error(d.error?.message||'OpenCode 目标执行失败'));
   else if(!driver.active||type==='session.execution.interrupted')driver.resolve();
   return;
  }
  if(type==='session.step.ended'&&d.tokens){
   const t=d.tokens;
   emit({kind:'usage',scope:'model-call',callId:d.assistantMessageID,usage:{
    prompt_tokens:t.input+t.cache.read+t.cache.write,completion_tokens:t.output+t.reasoning,cached_tokens:t.cache.read}});
   return;
  }
  let row;
  if(type==='session.text.delta'||type==='session.reasoning.delta'){
   row={sessionUpdate:type==='session.text.delta'?'agent_message_chunk':'agent_thought_chunk',messageId:d.assistantMessageID,
    content:{type:'text',text:d.delta}};
  }else if(type.startsWith('session.tool.')){
   const tool=tools.get(d.id)??{name:d.name};
   if(d.input)tool.input=d.input;
   const state=type==='session.tool.success'?'completed':type==='session.tool.failed'
     ?(tool.denied||d.error?.type==='permission.rejected'?'denied':d.error?.type==='aborted'?'cancelled':'failed'):'in_progress';
   if(state==='in_progress')tools.set(d.id,tool);else tools.delete(d.id);
   const output=d.error?.message??d.content?.filter(x=>x.type==='text').map(x=>x.text).join('\n');
   row={sessionUpdate:type==='session.tool.input.started'?'tool_call':'tool_call_update',toolCallId:d.id,
    name:tool.name,status:state,rawInput:tool.input,rawOutput:{metadata:d.metadata},
    ...(output?{content:[{type:'content',content:{type:'text',text:output}}]}:{})};
  }else if(type.startsWith('session.compaction.')){
   row={sessionUpdate:'session_info_update',_meta:{'opencode/compaction':{status:type.split('.').at(-1),...d}}};
  }
  if(row)update('session/update',{sessionId:sessionID,update:row});
 }
 async function ask(method,p){
  if(method==='natsum.shell'){
   if(!shellEnabled||!sessionID||!p.id||commands.has(p.id))throw Error('No active shell grant');
   const input=p.input,controller=new AbortController();
   const {signal}=controller;
   commands.set(p.id,controller);
   try{
    if(input.workdir&&!await workspacePath(runtime.workspace,input.workdir))throw Error('Outside the workspace');
    if(manualApproval(runtime)){
     const options=[{id:'once',label:'允许一次'},{id:'reject',label:'拒绝'}];
     const decision=await choosePermission({id:p.id,name:'shell',summary:input.command,preview:input,options},{signal});
     if(decision!=='once')throw Error('用户拒绝此操作');
    }
    const cwd=resolve(runtime.workspace,input.workdir||'.');
    return await windowsCommand(input,{cwd,signal});
   }finally{commands.delete(p.id);}
  }
  if(!driver)throw Error('OpenCode 目标已结束');
  if(method==='form.created')return formAnswer(p);
  if(method!=='permission.asked')throw Error('未知的 OpenCode 权限请求');
  const tool=tools.get(p.source?.id),input=tool?.input??p.metadata;
  const edit=p.action==='edit',manual=manualApproval(runtime);
  if((edit&&!await permittedEdit(runtime,input,p.resources))||
      ((windows||runtime.permission==='read-only'&&!manual||process.env.NATSUM_FILE_TOOLS_ONLY==='1')&&p.action==='shell')){
   if(tool)tool.denied=true;
   return 'reject';
  }
  if(hostFileApproval(p.action))return 'once';
  if(runtime.permission==='workspace-write'&&edit)return 'once';
  if(!manual&&!runtime.approvalPrompts&&runtime.permission!=='workspace-write'){
   if(edit)return 'once';
   if(runtime.permission==='danger-full-access')return 'once';
   if(p.action!=='read')return 'reject';
   return localRead({name:'read',kind:'read',rawInput:input,locations:p.resources?.map(path=>({path}))})?'once':'reject';
  }
  const options=[{id:'once',label:'允许一次'},{id:'reject',label:'拒绝'}];
  const decision=await choosePermission({id:p.source?.id??p.id,name:p.action,summary:p.message||p.resources?.join(', '),preview:{input,resources:p.resources},options})??'reject';
  if(tool&&decision==='reject')tool.denied=true;
  return decision;
 }
 // 端口仅限 loopback，绑定一次性凭证后立即停止监听。插件和 ACP 同进程、
 // 同一原生会话，共用上游的目标状态和权限规则。
 const server=createServer(socket=>{
  clients.add(socket);socket.setTimeout(5000,()=>socket.destroy());
  let authed=false;
  const link=rpcProcess({stdin:socket,stdout:socket,once:(name,fn)=>socket.once(name==='exit'?'close':name,fn)},(method,p)=>{
   if(!authed){
    if(bridge||method!=='hello'||p.secret!==secret){socket.destroy();return;}
    authed=true;socket.setTimeout(0);server.close();bridge=link;ready.resolve(link);return;
   }
   try{event(method,p);}catch(error){driver?.reject(error);}
  },(method,p)=>authed?ask(method,p):Promise.reject(Error('OpenCode 插件未绑定')));
  socket.once('close',()=>{
   clients.delete(socket);
   if(authed){
    closed=true;
    for(const controller of commands.values())controller.abort();
    driver?.reject(Error('OpenCode 目标通道已关闭'));
   }
  });
 });
 await new Promise((resolve,reject)=>server.once('error',reject).listen(0,'127.0.0.1',resolve));
 server.unref();
 async function call(method){
  if(closed)throw Error('OpenCode 目标通道已关闭');
  let timeout;
  const limit=new Promise((_,reject)=>{timeout=setTimeout(()=>reject(Error('OpenCode 目标插件无响应')),6000);});
  try{return await Promise.race([ready.promise.then(link=>link.call(method,{sessionID})),limit]);}
  finally{clearTimeout(timeout);}
 }
 const show=async()=>{
  const g=await call('show');
  if(!g)return {goal:null};
  const {id,objective,status,reason,rounds,maxRounds,updatedAt}=g;
  return {goal:{threadId:sessionID,id,objective,status,reason,rounds,maxRounds,updatedAt}};
 };
 return {
  plugin:{package:fileURLToPath(new URL('.',import.meta.url)),options:{port:server.address().port,secret,windowsShell:shellEnabled}},
  bind(id){sessionID=id;},show,
  async run(submit,command){
   // /init、/review 和 MCP prompt 也走 OpenCode command()。技能和
   // /compact 则由 ACP 直接跟踪，避免交叉订阅造成重复的文字、授权或工具。
   const isGoal=command==='goal';
   if(!isGoal&&!(await call('commands')).includes(command))return submit();
   if(isGoal&&(runtime.planMode||runtime.parentWorkflowSession))throw Error('请在独立的普通会话中使用目标');
   if(driver)throw Error('已有运行中的命令');
   driver={...Promise.withResolvers(),active:false,running:false,stream:new Map()};
   driver.promise.catch(()=>{});
   try{
    await call('watch');
    const result=await submit();
    if(result.stopReason!=='end_turn')return result;
    if(!isGoal){
     // 第三方命令也可以没有模型轮次，使用内核原生 wait 而非猜测耗时。
     await bridge.call('wait',{sessionID});
     if(!driver.started)driver.resolve();
    }
    await driver.promise;
    return result;
   }finally{
    driver=undefined;tools.clear();
    if(!closed&&bridge)await call('release');
   }
  },
  get active(){return !!driver;},
  async interrupt(pause){
   const current=driver;
   if(!current)return;
   if(current.running||!current.active)await call('interrupt');
   // 等待后台通知时已经没有可中断的 execution。原生 interrupt 此时
   // 不会发事件，只能发送 /goal pause 让目标真正停下来。
   if(driver===current&&current.active&&!current.running){
    const result=await pause();
    if(result.stopReason!=='end_turn')throw Error('OpenCode 未暂停等待中的目标');
   }
  },
  close(){closed=true;if(server.listening)server.close();for(const socket of clients)socket.destroy();},
 };
}
