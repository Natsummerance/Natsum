// DSH-style policy for the Claude Agent SDK: the Natsum permission mode is the
// sandbox. Operations inside it run silently; confirmation dialogs are opt-in via
// runtime.approvalPrompts. Operations outside it are denied with a reason the
// model can adapt to, never as a silent success.
import {basename,dirname,isAbsolute,join} from 'node:path';
import {choosePermission,elicit,question,workspacePath} from '../native-runtime.mjs';
const WRITE_TOOLS=new Set(['Write','Edit','MultiEdit','NotebookEdit']);
const TEAM_TOOLS=['Agent','Task','TeamCreate','TeamDelete','SendMessage'];
const READ_TOOLS=['Read','Glob','Grep','AskUserQuestion'];
const EDIT_REQUESTS=[...WRITE_TOOLS,'Bash','PowerShell','EnterWorktree','ExitWorktree'];
// The SDK may enter Plan in the middle of an ordinary turn. Its canUseTool
// callback still points at the original runtime object. A native status may
// narrow that grant and later restore it, but can never widen the initial one.
const activePlans=new WeakSet();
export function observePermissionMode(runtime,message){
 if(message.type!=='system'||message.subtype!=='status'||message.agent_id||message.parent_tool_use_id)return;
 if(message.permissionMode==='plan')activePlans.add(runtime);
 else if(['default','acceptEdits','bypassPermissions','dontAsk','auto'].includes(message.permissionMode))activePlans.delete(runtime);
}
function authority(runtime){
 if(runtime.planMode||activePlans.has(runtime))return 'read-only';
 return ['workspace-write','danger-full-access'].includes(runtime.permission)?runtime.permission:'read-only';
}
// 普通只读和计划是两种独立状态。只读要限制 SDK 实际提供的工具，
// 不能借用 plan，否则普通提问会触发写计划和远端 Auto 分类器。
export function sdkPermissions(runtime,nativeHooks){
 const mode=authority(runtime),readonly=mode==='read-only',teams=runtime.teamEnabled!==false;
 // SDK acceptEdits can admit a call without canUseTool. Apply the workspace
 // boundary in the SDK itself and keep requested confirmations as native rules.
 const options={
  permissionMode:runtime.planMode?'plan':readonly?'default':mode==='danger-full-access'?'bypassPermissions':'acceptEdits',
  allowDangerouslySkipPermissions:mode==='danger-full-access',
  settings:{useAutoModeDuringPlan:false,...(nativeHooks&&Object.keys(nativeHooks).length?{hooks:nativeHooks}:{}),
   ...(mode==='workspace-write'?{permissions:{blockWritesOutsideWorkingDirectories:true,
      ...(runtime.approvalPrompts?{ask:EDIT_REQUESTS}:{})}}:{})},
  disallowedTools:['WebSearch',...(!teams?TEAM_TOOLS:[]),...(readonly&&!runtime.planMode?EDIT_REQUESTS:[])],
  canUseTool:(name,args,context)=>nativePermission(name,args,context,runtime),
  onElicitation:(request,{signal})=>elicit(request.message,request.requestedSchema,request,{signal}),
 };
 if(readonly&&!runtime.planMode){
  if(runtime.parentWorkflowSession)return {...options,tools:READ_TOOLS,mcpServers:{},strictMcpConfig:true};
  options.tools=[...READ_TOOLS,'ToolSearch','LSP','ListMcpResourcesTool','ReadMcpResourceTool',
   'TaskGet','TaskList','TaskOutput',...(teams?TEAM_TOOLS:[])];
 }
 return options;
}
export async function nativePermission(name,args,context,runtime={}){
 const mode=authority(runtime);
 const prompts=runtime.approvalPrompts===true;
 const allow=(classification='user_temporary',updatedPermissions)=>({behavior:'allow',updatedInput:args,toolUseID:context.toolUseID,decisionClassification:classification,...(updatedPermissions?{updatedPermissions}:{})});
 const deny=(message,interrupt=false)=>({behavior:'deny',message,toolUseID:context.toolUseID,decisionClassification:'user_reject',...(interrupt?{interrupt:true}:{})});
 const interaction={signal:context.signal};
 if(name==='AskUserQuestion'){
  const rows=args.questions.map((q,i)=>({id:String(i),header:q.header,question:q.question,
   options:q.options?.map(o=>({id:o.label,label:o.label,description:o.description,preview:o.preview})),
   multiple:q.multiSelect,allowFreeText:true}));
  const answer=await question(rows,{...args,id:context.toolUseID},interaction);
  if(answer.cancelled)return deny('用户取消问题');
  return {...allow(),updatedInput:{...args,answers:Object.fromEntries(rows.map(({id,question})=>{
   const value=answer.answers[id];return [question,Array.isArray(value)?value.join(', '):value];
  }))}};
 }
 if(name==='ExitPlanMode'){
  const id=context.toolUseID;
  const answer=await question([{id:'plan',header:'计划',question:'批准并退出计划模式？',detail:args.plan,
   intent:{kind:'plan-review',approve:'approve',callId:id},allowFreeText:true,multiple:false,
   options:[{id:'approve',label:'批准'},{id:'revise',label:'继续计划'}]}],{id,name,preview:args},interaction);
  if(answer.cancelled)return deny('用户取消计划审批',true);
  const decision=answer.answers?.plan;
  if(decision==='approve')return allow();
  return deny(decision&&decision!=='revise'?String(decision):'用户要求继续完善计划');
 }
 if(runtime.teamEnabled===false&&TEAM_TOOLS.includes(name))return deny('Agent teams are disabled');
 if(mode==='danger-full-access')return allow('config');
 const path=args?.file_path??args?.path??args?.notebook_path;
 if(mode==='read-only'){
  // A workspace ask rule survives EnterPlanMode. The SDK still needs its
  // private plan document, and only ExitPlanMode asks to approve the plan.
  if((runtime.planMode||activePlans.has(runtime))&&runtime.profile&&WRITE_TOOLS.has(name)&&
     typeof path==='string'&&isAbsolute(path)&&dirname(path)===join(runtime.profile,'plans')&&
     /^[\w-]+\.md$/.test(basename(path))&&await workspacePath(runtime.profile,path))return allow('config');
  if(EDIT_REQUESTS.includes(name))return deny('This Natsum session is read-only');
  if(!name.startsWith('mcp__')||name.startsWith('mcp__natsum_web__'))return allow('config');
  if(!prompts)return deny('This MCP tool needs explicit permission in a read-only session');
 }
 if(WRITE_TOOLS.has(name)&&!await workspacePath(runtime.workspace,path))return deny('Outside the authorized Natsum workspace');
 if(prompts){
  // Never turn a tool confirmation into a mode change, an additional root
  // or a permanent write to project/user settings. Preserve valid native
  // session rules verbatim, or omit the complete suggestion as a unit.
  const proposed=context.suggestions??[];
  const suggestions=mode==='workspace-write'&&proposed.every(s=>s.destination==='session'&&
   s.type==='addRules'&&s.behavior==='allow'&&s.rules?.length&&s.rules.every(rule=>rule.toolName===name))?proposed:[];
  const decision=await choosePermission({id:context.toolUseID,name,summary:context.decisionReason??name,
   preview:{input:args,blockedPath:context.blockedPath,suggestions},
   options:[{id:'allow_once',label:'允许本次'},...(suggestions.length?[{id:'allow_native_suggestions',label:'允许并采用原生权限建议'}]:[]),{id:'deny',label:'拒绝'},{id:'cancel',label:'取消当前执行'}]},interaction);
  if(decision==='allow_once')return allow();
  if(decision==='allow_native_suggestions')return allow('user_permanent',suggestions);
  return decision===undefined||decision==='cancel'?deny('用户取消此操作',true):deny('用户拒绝此操作');
 }
 return allow('config');
}
