// Codex app-server v2 请求和应答。授权选项携带的原生策略对象必须原样返回。
import {isAbsolute} from 'node:path';
import {choosePermission,elicit,question,workspacePath} from '../native-runtime.mjs';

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

async function permittedApproval(method,p,runtime){
 if(!runtime||(!runtime.planMode&&runtime.permission==='danger-full-access'))return true;
 if(method==='item/permissions/requestApproval')return withinScope(runtime,p.permissions);
 // Under on-request, file changes inside the sandbox need no override.
 // The callback has no patch paths and grantRoot is not the set of targets.
 if(method==='item/fileChange/requestApproval')return false;
 if(method!=='item/commandExecution/requestApproval')return true;
 if(p.additionalPermissions)return withinScope(runtime,p.additionalPermissions);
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
export async function codexRequest(method,p,runtime){
 if(!await permittedApproval(method,p,runtime)){
  if(method==='item/permissions/requestApproval')return {permissions:{},scope:'turn'};
  // "cancel" interrupts the whole turn. A mode boundary declines this
  // operation only, so the native agent may continue with a scoped action.
  return {decision:'decline'};
 }
 if(method==='item/commandExecution/requestApproval'||method==='item/fileChange/requestApproval'){
  const decisions=p.availableDecisions??['accept','acceptForSession','decline','cancel'];
  const selected=await choosePermission({id:p.itemId,name:method,summary:p.command??p.reason??method,
   detail:[p.command&&p.reason,p.grantRoot,p.additionalPermissions&&describePermissions(p.additionalPermissions)].filter(Boolean).join('\n'),
   preview:p,options:decisions.map(approvalOption)});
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
