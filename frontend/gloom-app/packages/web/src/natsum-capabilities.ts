import type {GloomSlashCommand} from "@gloom/shared";
import type {WorkspaceInfo} from "./natsum-files.js";
import type {createPreferences} from "./natsum-preferences.js";
import type {Runtime} from "./natsum-offline.js";
import {localValue} from "./natsum-workspace.js";

type Kernel=NonNullable<WorkspaceInfo["executors"]>[number];
const automatic=(id:string)=>id==="auto"||id==="model";
type ModeMap=Record<string,unknown>;
function override(kernel:Kernel,preset:string) {
  const presets=kernel.capabilities?.presetCapabilities as Record<string,ModeMap>|undefined;
  return presets?.[preset];
}
/** 预设覆盖的是整张授权表。审批只改变已有权限的实现，不得新增授权。 */
export function nativePermissionMode(kernel:Kernel|undefined,preset:string,key:string,approvals:boolean) {
  if(!kernel?.ready)return;
  const caps=kernel.capabilities,selected=override(kernel,preset);
  const modes=(selected?.permissionModes??caps?.permissionModes) as ModeMap|undefined;
  const value=modes?.[key];
  if(typeof value!=="string"||!value.trim())return;
  const prompts=(selected?.approvalPermissionModes??caps?.approvalPermissionModes) as ModeMap|undefined;
  const approval=approvals&&prompts?.[key];
  return typeof approval==="string"&&approval.trim()?approval:value;
}
export function supportsKernelFeature(kernel:Kernel,preset:string,feature:string){
  if(!kernel.ready)return false;
  const caps=kernel.capabilities;
  const selected=override(kernel,preset);
  const enabled=(key:string)=>(selected?.[key]??caps?.[key])===true;
  if(feature==="nativePlan"||feature==="planMode")return enabled("planMode")&&enabled("nativePlan")
    &&!!nativePermissionMode(kernel,preset,"plan",false)&&!!nativePermissionMode(kernel,preset,"read-only",false);
  if(feature==="read-only"||feature==="workspace-write"||feature==="danger-full-access")
    return !!nativePermissionMode(kernel,preset,feature,false);
  return enabled(feature);
}
function candidates(info:WorkspaceInfo,executor:string){
  return (info.executors??[]).filter(k=>automatic(executor)?k.ready:k.id===executor);
}
// 另一窗口发起、排队或恢复的运行都可能与本地选择不同。只在运行期间使用宿主实际选核。
export function effectiveExecutor(selected:string,turn?:{state:string;executor?:string}) {
  return turn?.state==="running"&&turn.executor&&!automatic(turn.executor)?turn.executor:selected;
}
export function activeKernel(runtime:Runtime) {
  const view=runtime.getView();
  const executor=effectiveExecutor(view.executor,view.turns.at(-1));
  return runtime.info.executors?.find(kernel=>kernel.id===executor);
}
function available(runtime:Runtime,feature:string,any:boolean) {
  const view=runtime.getView(),selected=activeKernel(runtime);
  const test=(k:Kernel)=>supportsKernelFeature(k,view.mode.preset??"standard",feature);
  if(selected)return test(selected);
  const choices=candidates(runtime.info,effectiveExecutor(view.executor,view.turns.at(-1)));
  return choices.length>0 && (any?choices.some(test):choices.every(test));
}
export const kernelCapability=(runtime:Runtime,feature:string)=>available(runtime,feature,false);
export const kernelCapabilityAny=(runtime:Runtime,feature:string)=>available(runtime,feature,true);
export function hasSessionFeature(info:WorkspaceInfo,executor:string,preset:string,name:string) {
  return candidates(info,executor).some(kernel=>supportsKernelFeature(kernel,preset,name));
}

// 插件挂载也会发送偏好通知。只有相关开关改变时，才刷新主对话及辅助对话的操作目录。
export function watchCommandPlugins(preferences:ReturnType<typeof createPreferences>["adapter"]|undefined,changed:()=>void){
  const enabled=(name:string)=>{
    const key=name==="planMode"?"plugin.ui-plan":name==="goals"?"plugin.ui-goal":undefined;
    return !key||preferences?.getSnapshot().values[key]!==false;
  };
  const current=()=>[enabled("planMode"),enabled("goals")].join("/");
  let prior=current();
  const dispose=preferences?.subscribe(()=>{
    const next=current();
    if(prior!==next){prior=next;changed();}
  });
  return {enabled,dispose};
}

const controls=[
  ["compact","nativeCompaction","压缩当前会话上下文"],
  ["goal","goals","设置当前会话目标"],
  ["plan","planMode","切换计划模式"],
  ["workflow","workflow","在对话中执行工作流"],
] as const;
// 内核 SDK 列表中也包含 TUI 专用操作。窗口内优先使用已有的 Gloom 入口。
const settings:Record<string,string>={
  mcp:"mcps",model:"modelProvider",llama:"modelProvider",config:"general",agents:"subagents",
  permission:"agentBehavior",permissions:"agentBehavior",usage:"usage",skills:"skills",
};
export function openSettingsCommand(text:string){
  const match=/^\/([a-z-]+)$/i.exec(text.trim());
  const name=match?.[1]?.toLowerCase();
  const target=name&&Object.hasOwn(settings,name)?settings[name]:undefined;
  if(!target||typeof window==="undefined")return false;
  return !window.dispatchEvent(new CustomEvent("natsum:open-settings",{detail:target,cancelable:true}));
}
const unavailable=new Set(["feedback","clear","color","heapdump","workflow-launch-exec","fast","auto-mode-setup",
  "fewer-permission-prompts","team-onboarding","focus","rename"]);
const claudeCommands=new Set(["output-style","effort","autocompact","context"]);
export function slashCatalog(info:WorkspaceInfo,changed:()=>void) {
  let key="",loading=false,items:GloomSlashCommand[]=[];
  let generation=0;
  let scope:{sessionId:string;executor:string;selection?:{id:string;provider:string;effort?:string}};
  function commands(sessionId:string,executor:string,preset:string,selection:typeof scope.selection|null,actual:string,supports:(name:string)=>boolean){
    const visible=controls.filter(([,feature])=>supports(feature));
    const next=JSON.stringify([sessionId,executor,actual,preset,selection?.provider,selection?.id,selection?.effort,visible.map(([name])=>name)]);
    if(next!==key){
      key=next;generation++;loading=false;scope={sessionId,executor,selection:selection??undefined};
      items=visible.map(([name,,description])=>({name,description,source:"builtin"}));
      if(executor==="codex")items.push({name:"review",description:"审查工作区改动、分支或提交",source:"builtin"});
      if(executor==="dsh")items.push({name:"export",description:"导出会话为 ZIP 或 Markdown",source:"builtin"});
    }
    return items;
  }
  async function refresh(allowNative:boolean) {
    if(loading||!scope)return;
    loading=true;
    const version=generation,{executor,sessionId,selection}=scope;
    const list=localValue<{commands:{name:string;description?:string;enabled?:boolean}[]}>("gloom",{
      service:"commands",method:"list",executor,args:[{workspacePath:info.root}],
    });
    // 仅在实际打开候选菜单时请求 CLI，避免切换内核、打开首页就创建空会话。
    const query=allowNative&&selection&&!automatic(executor)
      ? localValue<{slashCommands:GloomSlashCommand[]}>("gloom",{
          service:"session",method:"readWorkspacePresentation",executor,args:[{
            sessionId,workspacePath:info.root,selection:{providerId:selection.provider,modelId:selection.id,
              ...(selection.effort?{options:{reasoningLevel:selection.effort}}:{})},
          }],
        }) : undefined;
    const [custom,native]=await Promise.allSettled([list,query]);
    if(version!==generation)return;
    loading=false;
    const merged=new Map(items.filter(item=>controls.some(([name])=>name===item.name)
      || (item.name==="review"&&executor==="codex") || (item.name==="export"&&executor==="dsh")).map(item=>[item.name,item]));
    function add(command:GloomSlashCommand){
      const name=command.name?.trim().replace(/^\/+/,"");
      if(!name||/\s/.test(name)||controls.some(([reserved])=>reserved===name.toLowerCase()))return;
      if(command.source!=="custom"&&(name.startsWith("_")||unavailable.has(name)
        ||(executor!=="claude"&&claudeCommands.has(name))||(executor==="opencode"&&name==="report")))return;
      merged.set(name,{...command,name,description:command.description??""});
    }
    for(const cmd of native.status==="fulfilled"?native.value?.slashCommands??[]:[])add(cmd);
    for(const cmd of custom.status==="fulfilled"?custom.value?.commands??[]:[]){
      if(cmd.enabled)add({name:cmd.name,description:cmd.description??"",source:"custom"});
    }
    const updated=[...merged.values()];
    if(JSON.stringify(updated)!==JSON.stringify(items)){items=updated;changed();}
  }
  return {commands,refresh,dispose(){generation++;}};
}
