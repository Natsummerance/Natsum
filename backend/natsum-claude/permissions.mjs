// DSH-style policy for the Claude Agent SDK: the Natsum permission mode is the
// sandbox. Operations inside it run silently; confirmation dialogs are opt-in via
// runtime.approvalPrompts. Operations outside it are denied with a reason the
// model can adapt to, never as a silent success.
import {choosePermission} from '../native-runtime.mjs';
const WRITE_TOOLS=new Set(['Write','Edit','MultiEdit','NotebookEdit']);
// A read-only workflow step is a question, not a request for a project plan.
// Restrict the SDK's tool surface before it starts, including tools that do
// not normally ask canUseTool for permission. Explicit plan turns stay native.
export function sdkPermissions(runtime){
 if(runtime.planMode)return {permissionMode:'plan'};
 if(runtime.permission==='read-only'){
  if(runtime.parentWorkflowSession)return {permissionMode:'default',
   tools:['Read','Glob','Grep','AskUserQuestion'],mcpServers:{},strictMcpConfig:true};
  return {permissionMode:'plan'};
 }
 return {permissionMode:runtime.permission==='danger-full-access'?'bypassPermissions':runtime.approvalPrompts?'default':'acceptEdits'};
}
export async function nativePermission(name,args,context,runtime={}){
 const mode=runtime.permission??'read-only';
 const prompts=runtime.approvalPrompts===true;
 const allow=(classification='user_temporary',updatedPermissions)=>({behavior:'allow',updatedInput:args,toolUseID:context.toolUseID,decisionClassification:classification,...(updatedPermissions?{updatedPermissions}:{})});
 const deny=(message,interrupt=false)=>({behavior:'deny',message,toolUseID:context.toolUseID,decisionClassification:'user_reject',...(interrupt?{interrupt:true}:{})});
 const inside=path=>{
  const root=runtime.workspace;
  if(!root||typeof path!=='string')return true;
  const base=root.endsWith('/')?root:root+'/';
  return path===root||path.startsWith(base);
 };
 if(mode==='danger-full-access')return allow();
 if(mode==='read-only')return WRITE_TOOLS.has(name)?deny('This Natsum session is read-only'):allow();
 // workspace-write
 if(prompts){
  const suggestions=context.suggestions??[];
  const decision=await choosePermission({id:context.toolUseID,name,summary:context.decisionReason??name,
   preview:{input:args,blockedPath:context.blockedPath,suggestions},
   options:[{id:'allow_once',label:'允许本次'},...(suggestions.length?[{id:'allow_native_suggestions',label:'允许并采用原生权限建议'}]:[]),{id:'deny',label:'拒绝'},{id:'cancel',label:'取消当前执行'}]});
  if(decision==='allow_once')return allow();
  if(decision==='allow_native_suggestions')return allow('user_permanent',suggestions);
  return decision===undefined?deny('用户拒绝此操作',true):deny('用户拒绝此操作');
 }
 const path=args?.file_path??args?.path??args?.notebook_path;
 if(WRITE_TOOLS.has(name)&&!inside(path))return deny('Outside the authorized Natsum workspace');
 return allow();
}