import type {GloomSlashCommand} from "@gloom/shared";
import type {WorkspaceInfo} from "./natsum-files.js";
import type {Runtime} from "./natsum-offline.js";
import {localValue} from "./natsum-workspace.js";

type Kernel=NonNullable<WorkspaceInfo["executors"]>[number];
const automatic=(id:string)=>id==="auto"||id==="model";
export function supportsKernelFeature(kernel:Kernel,preset:string,feature:string){
  const caps=kernel.capabilities;
  const overrides=caps?.presetCapabilities as Record<string,Record<string,boolean>>|undefined;
  const enabled=(key:string)=>(overrides?.[preset]?.[key]??caps?.[key])===true;
  // Legacy adapters can report plan events without providing a native planning mode.
  if(feature==="nativePlan"||feature==="planMode")return kernel.ready&&enabled("planMode")&&enabled("nativePlan");
  return enabled(feature);
}
function candidates(info:WorkspaceInfo,executor:string){
  return (info.executors??[]).filter(k=>automatic(executor)?k.ready:k.id===executor);
}
export function activeKernel(runtime:Runtime) {
  const view=runtime.getView(),kernels=runtime.info.executors ?? [];
  if(!automatic(view.executor))return kernels.find(kernel=>kernel.id===view.executor);
  const turn=view.turns.at(-1);
  // 自动路由的历史结果不能决定下一次任务。只有正在运行的轮次有已确认的执行器。
  return turn?.state==="running" && turn.requestedExecutor===view.executor && turn.executor
    ? kernels.find(kernel=>kernel.id===turn.executor) : undefined;
}
function available(runtime:Runtime,feature:string,any:boolean) {
  const view=runtime.getView(),selected=activeKernel(runtime);
  const test=(k:Kernel)=>supportsKernelFeature(k,view.mode.preset??"standard",feature);
  if(selected)return test(selected);
  const choices=candidates(runtime.info,view.executor);
  return choices.length>0 && (any?choices.some(test):choices.every(test));
}
export const kernelCapability=(runtime:Runtime,feature:string)=>available(runtime,feature,false);
export const kernelCapabilityAny=(runtime:Runtime,feature:string)=>available(runtime,feature,true);
export function hasSessionFeature(info:WorkspaceInfo,executor:string,preset:string,name:string) {
  return candidates(info,executor).some(kernel=>supportsKernelFeature(kernel,preset,name));
}

const controls=[
  ["compact","nativeCompaction","压缩当前会话上下文"],
  ["goal","goals","设置当前会话目标"],
  ["plan","planMode","切换计划模式"],
  ["workflow","workflow","打开工作流"],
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
  function commands(sessionId:string,executor:string,preset:string,selection:typeof scope.selection|null){
    const next=JSON.stringify([sessionId,executor,preset,selection?.provider,selection?.id,selection?.effort]);
    if(next!==key){
      key=next;generation++;loading=false;scope={sessionId,executor,selection:selection??undefined};
      items=controls.filter(([,feature])=>hasSessionFeature(info,executor,preset,feature))
        .map(([name,,description])=>({name,description,source:"builtin"}));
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
