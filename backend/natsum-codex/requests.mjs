// Codex app-server v2 请求和应答。授权选项携带的原生策略对象必须原样返回。
import {dirname,isAbsolute,win32} from 'node:path';
import {lstat,realpath} from 'node:fs/promises';
import {choosePermission,elicit,manualApproval,question,workspacePath} from '../native-runtime.mjs';

// The native app-server can ask to retry a command without *any* sandbox.
// A turn approval may authorize a narrower overlay, never change the mode.
// Both wire encodings may be present in one request on the pinned CLI.
async function withinScope(runtime,permissions){
 const fs=permissions?.fileSystem;
 if(!fs)return true;
 const writes=new Set(fs.write??[]);
 for(const entry of fs.entries??[]){
  if(entry.access==='write'){
   if(entry.path?.type!=='path')return false;
   writes.add(entry.path.path);
  }else if(!['read','deny','none'].includes(entry.access))return false;
 }
 if(!writes.size)return true;
 if(runtime.planMode||runtime.permission!=='workspace-write')return false;
 for(const path of writes){
  if(typeof path!=='string'||!isAbsolute(path)||!await workspacePath(runtime.workspace,path))return false;
 }
 return true;
}

// Windows Codex labels even a plain "cat file" as unknown. Require the
// complete invocation from a system PowerShell installation, then allow
// only simple read/list/search arguments. No expressions or redirection.
export function windowsRead(command,cmd,env=process.env){
 if(typeof command!=='string'||typeof cmd!=='string'||!/^[\p{L}\p{N}_.:/\\, -]+$/u.test(cmd))return false;
 const system=env.SYSTEMROOT||env.SystemRoot||env.WINDIR;
 const programs=env.PROGRAMFILES||env.ProgramFiles;
 const roots=[system && win32.join(system,'System32/WindowsPowerShell/v1.0/powershell.exe'),
  programs && win32.join(programs,'PowerShell/7/pwsh.exe')];
 const match=command.match(/^"([^"]+)" (?:-NoProfile )?-Command '([^']+)'$/i);
 if(!match||match[2]!==cmd)return false;
 // app-server may render the executable with escaped separators, while
 // commandActions and cwd remain raw. Match only these two exact encodings.
 const executable=match[1].toLowerCase();
 if(!roots.some(path=>path&&[path,path.replaceAll('\\','\\\\')].some(name=>name.toLowerCase()===executable)))return false;
 const [raw,...args]=cmd.split(/ +/), name=raw.toLowerCase();
 if(!['cat','type','get-content','gc','ls','dir','get-childitem','select-string','rg'].includes(name))return false;
 if(name==='rg'&&args.some(arg=>arg.startsWith('-')&&!/^(?:--files|--|-[nliSwF]+)$/.test(arg)))return false;
 return args.every(a=>!a.startsWith('\\')&&!a.startsWith('/')&&!a.includes(':')&&!a.split(/[\\/]/).includes('..'));
}

// Codex 的纯读取工具通过统一执行器上报。原生分类只用于选候选，
// 再核对完整命令，管道、重定向、替换、可执行选项均走手动审批。
async function nativeRead(p,runtime){
 if(!manualApproval(runtime)||p.kind!=='command'||p.reason||p.networkApprovalContext||
    p.additionalPermissions||p.commandActions?.length!==1)return false;
 const action=p.commandActions[0],cmd=action.command;
 if(process.platform==='win32'&&windowsRead(p.command,cmd))
  return await workspacePath(runtime.workspace,p.cwd)&&(!action.path||await workspacePath(runtime.workspace,action.path));
 if(!['read','listFiles','search'].includes(action.type)||typeof cmd!=='string'||
    !/^[\p{L}\p{N}_.:/@, -]+$/u.test(cmd))return false;
 const command=p.command??'';
 const shells=['/bin/zsh','/bin/bash','/bin/sh','/usr/bin/bash','/usr/bin/zsh','/usr/bin/sh'];
 if(command!==cmd&&!shells.some(shell=>['-c','-lc'].some(flag=>
    command===shell+' '+flag+" '"+cmd+"'"||!cmd.includes(' ')&&command===shell+' '+flag+' '+cmd)))return false;
 const [name,...args]=cmd.split(/ +/);
 if(action.type==='read'){
  if(!['cat','head','tail','sed'].includes(name))return false;
  if(name==='sed'&&!/^sed -n [0-9]+(?:,[0-9]+)?p [\p{L}\p{N}_.:/@-]+$/u.test(cmd))return false;
 }else if(action.type==='listFiles'){
  if(!['ls','rg'].includes(name))return false;
 }else if(!['grep','rg'].includes(name))return false;
 if(name==='rg'&&args.some(a=>a.startsWith('-')&&!/^(?:--files|--|-[nliSwF]+)$/.test(a)))return false;
 return !action.path||workspacePath(runtime.workspace,action.path);
}

async function singleOutsidePath(path){
 if(!isAbsolute(path)||path.includes('\0')||path.split(/[\\/]/).includes('..'))return false;
 try{
  const parent=dirname(path);
  if(await realpath(parent)!==parent||!await workspacePath(parent,path))return false;
  try{
   const info=await lstat(path);
   return info.isFile()&&info.nlink===1;
  }catch(error){return error.code==='ENOENT';}
 }catch{return false;}
}

async function permittedApproval(method,p,runtime,changes){
 if(!runtime||(!runtime.planMode&&runtime.permission==='danger-full-access'))return true;
 if(runtime.hostFileToolsOnly)return false;
 if(method==='item/permissions/requestApproval')return withinScope(runtime,p.permissions);
 // Under on-request, file changes inside the sandbox need no override.
 // The callback has no patch paths and grantRoot is not the set of targets.
 if(method==='item/fileChange/requestApproval'){
  // grantRoot 不是补丁目标。只接收同线程、同轮、同 item 已上报的实际变更。
  if(!Array.isArray(changes)||!changes.length)return false;
  if(runtime.planMode||(!manualApproval(runtime)&&runtime.permission!=='workspace-write'))return false;
  for(const change of changes){
   if(typeof change.path!=='string'||typeof change.diff!=='string'||!['add','update','delete'].includes(change.kind?.type))return false;
   if(change.kind?.move_path||change.kind?.movePath)return false;
   if(!await workspacePath(runtime.workspace,change.path)&&
      (changes.length!==1||!await singleOutsidePath(change.path)))return false;
  }
  return true;
 }
 if(method!=='item/commandExecution/requestApproval')return true;
 if(p.additionalPermissions)return withinScope(runtime,p.additionalPermissions);
 if(manualApproval(runtime)&&!p.reason&&!p.networkApprovalContext&&p.command&&
    await workspacePath(runtime.workspace,p.cwd))return true;
 // These two callbacks don't lift the underlying command's sandbox. A raw
 // command challenge carries no bounded grant, even on a network retry.
 return p.kind==='humanCommand'||p.kind==='writeStdin';
}

const labels={accept:'允许本次',acceptForSession:'本会话内允许',decline:'拒绝',cancel:'取消'};
function approvalOption(decision,index){
 const id=String(index);
 if(typeof decision==='string')return {id,label:labels[decision]??decision};
 const rule=decision?.acceptWithExecpolicyAmendment?.execpolicy_amendment;
 if(rule)return {id,label:'允许并更新执行策略',description:JSON.stringify(rule)};
 const network=decision?.applyNetworkPolicyAmendment?.network_policy_amendment;
 if(network)return {id,label:network.action==='allow'?'允许并更新网络策略':'拒绝并更新网络策略',description:network.host};
 return {id,label:JSON.stringify(decision)};
}
function describePermissions(permissions){
 const lines=[],{fileSystem,network}=permissions;
 if(network?.enabled!=null)lines.push(network.enabled?'允许联网':'禁用联网');
 for(const [mode,title] of [['read','读取'],['write','写入']]){
  for(const path of fileSystem?.[mode]??[])lines.push(title+' '+path);
 }
 for(const {path,access} of fileSystem?.entries??[]){
  const label=({read:'读取',write:'写入',none:'拒绝'})[access]??access;
  lines.push(label+' '+(path?.path??path?.pattern??JSON.stringify(path?.value??path)));
 }
 if(fileSystem?.globScanMaxDepth!=null)lines.push('最大目录深度 '+fileSystem.globScanMaxDepth);
 return lines.join('\n');
}
export async function codexRequest(method,p,runtime,changes){
 if(!await permittedApproval(method,p,runtime,changes)){
  if(method==='item/permissions/requestApproval')return {permissions:{},scope:'turn'};
  // "cancel" interrupts the whole turn. A mode boundary declines this
  // operation only, so the native agent may continue with a scoped action.
  return {decision:'decline'};
 }
 if(method==='item/commandExecution/requestApproval'||method==='item/fileChange/requestApproval'){
  const offered=p.availableDecisions??['accept','acceptForSession','decline','cancel'];
  if(method==='item/commandExecution/requestApproval'&&runtime&&offered.includes('accept')&&await nativeRead(p,runtime))
   return {decision:'accept'};
  const decisions=runtime&&runtime.permission!=='danger-full-access'
    ?offered.filter(value=>['accept','decline','cancel'].includes(value)):offered;
  const patch=changes?.map(change=>change.path+'\n'+change.diff).join('\n');
  const selected=await choosePermission({id:p.approvalId??p.itemId,name:method,summary:p.command??changes?.map(c=>c.path).join(', ')??p.reason??method,
   detail:[p.command&&p.reason,patch,p.grantRoot,p.additionalPermissions&&describePermissions(p.additionalPermissions)].filter(Boolean).join('\n'),
   preview:changes?{...p,changes}:p,options:decisions.map(approvalOption)});
  return {decision:selected===undefined?'cancel':decisions[Number(selected)]};
 }
 if(method==='item/permissions/requestApproval'){
  const permissions={};
  for(const key of ['fileSystem','network'])if(p.permissions?.[key]!=null)permissions[key]=p.permissions[key];
  // 扩权与普通执行审批无关。即使普通审批提示关闭也必须用户明确指定范围。
  const detail=describePermissions(permissions);
  const selected=detail&&await choosePermission({id:p.itemId,name:method,
   summary:p.reason||'请求额外权限',detail,preview:p,
   options:[{id:'turn',label:'仅本轮允许'},{id:'session',label:'本会话内允许'},{id:'decline',label:'拒绝'}]});
  return selected==='turn'||selected==='session'?{permissions,scope:selected}:{permissions:{},scope:'turn'};
 }
 if(method==='item/tool/requestUserInput'){
  const rows=p.questions??[];
  // 常规问答会进入会话历史，不把敏感输入送往普通文本框。
  if(rows.some(q=>q.isSecret))return {answers:{}};
  const result=await question(rows.map(q=>({id:q.id,header:q.header,question:q.question,
   options:q.options?.map(o=>({id:o.label,label:o.label,description:o.description})),
   allowFreeText:!q.options?.length||q.isOther!==false})),p);
  if(result.cancelled)return {answers:{}};
  const answers=Object.create(null);
  for(const q of rows){
   const answer=result.answers?.[q.id];
   if(answer!==undefined)answers[q.id]={answers:Array.isArray(answer)?answer:[answer]};
  }
  return {answers};
 }
 if(method==='mcpServer/elicitation/request'){
  const result=await elicit(p.message,p.requestedSchema,p);
  return {action:result.action,content:result.content??null,_meta:null};
 }
 throw Error('Unsupported native client request: '+method);
}

export function codexItemState(method,item){
 if(method==='item/started')return 'running';
 if(item.status==='declined')return 'denied';
 if(['interrupted','cancelled'].includes(item.status))return 'cancelled';
 if(item.status==='failed'||item.error||item.success===false||item.result?.isError===true)return 'failed';
 return 'succeeded';
}
