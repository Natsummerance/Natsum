import { ComposerPermission } from "@natsum/dumps-plugins";
import { useGloomIntl } from "@gloom/ui";
import { useMemo, useSyncExternalStore } from "react";
import type { Runtime } from "./natsum-offline.js";
import { usePlugins } from "./natsum-plugins.js";

// 权限请求与提问的原生 UI 已迁至 SessionPane 的时间线底部 dock
// （ui/src/v4/NatsumInteractionDock.tsx，复用原生 PermissionDialog/ElicitationDialog），
// 后台内核任务的确认轮询移入 natsum-chat.ts 的 createChat。本文件只保留
// composer 权限预设入口。工具/子代理活动概览由原生时间线行与子代理卡片承载，
// 原生没有聚合芯片，故不再自绘。

export function AgentPermission({runtime}: {runtime: Runtime}) {
  const plugins = usePlugins(runtime);
  const english=useGloomIntl().locale==="en-US";
  const adapter=runtime.modes.adapter;
  const executor=useSyncExternalStore(runtime.chat.subscribe,()=>runtime.getView().executor);
  const planned=useSyncExternalStore(adapter.subscribe,()=>adapter.getSnapshot().plan?.active===true);
  const source=useMemo(()=>{
    const labels:Record<string,string>=english
      ? {"read-only":"View only","workspace-write":"Workspace edits","danger-full-access":"Full access"}
      : {"read-only":"仅可查看","workspace-write":"工作区内修改","danger-full-access":"完全权限"};
    const modes:Record<string,string>=english
      ? {"read-only":"Manual","workspace-write":"Auto","danger-full-access":"Bypass"}
      : {"read-only":"手动模式","workspace-write":"自动模式","danger-full-access":"完全访问"};
    let prior:ReturnType<typeof adapter.getSnapshot>|undefined;
    let cached:ReturnType<typeof adapter.getSnapshot>;
    return {...adapter,getSnapshot(){
      const current=adapter.getSnapshot();
      if(current===prior)return cached;
      prior=current;
      const catalog=current.permissionCatalog,active=current.plan?.active;
      const restore=labels[current.permissions?.currentValue??""]??"";
      const options=catalog?.options.map(option=>{
        if(active&&option.value==="read-only")return {...option,description:english
          ? "Read-only during planning. Exit to restore "+restore
          : "计划模式下仅可查看，退出后恢复「"+restore+"」"};
        if(executor!=="claude"||!modes[option.value])return option;
        return {...option,description:"Claude Code · "+modes[option.value]+" · "+(english?labels[option.value]:option.description)};
      });
      cached={...current,...(active?{permissions:{currentValue:"read-only"},locked:true}:{}),
        ...(catalog&&options?{permissionCatalog:{...catalog,options}}:{})};
      return cached;
    }};
  },[adapter,english,executor]);
  return <div className="natsum-dumps-theme flex items-center" data-testid="natsum-composer-tools">
    {plugins["ui-permission-presets"] ? <ComposerPermission key={executor+"/"+planned} adapter={source}/> : <span>{english?"View only":"仅可查看"}</span>}
  </div>;
}
