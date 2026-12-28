import { ComposerPermission } from "@natsum/dumps-plugins";
import { useGloomIntl } from "@gloom/ui";
import { useMemo, useSyncExternalStore } from "react";
import type { Runtime } from "./natsum-offline.js";
import { activeKernel, hasSessionFeature, nativePermissionMode } from "./natsum-capabilities.js";

// 继续用 Dumps 的权限菜单和风险确认。授权由 modes 所有，当前轮的生效值由同一个会话投影提供。
function permissionProjection(runtime:Runtime,english:boolean) {
  const view=runtime.getView(),mode=view.mode,kernel=activeKernel(runtime);
  const preset=mode.preset??"standard",active=mode.plan?.active===true;
  const raw=runtime.modes.adapter.getSnapshot();
  const tail=view.turns.at(-1),run=tail?.state==="running"?tail:undefined;
  const current=mode.permissions?.currentValue;
  const executor=kernel?.id??view.executor;
  const supported=(key:string)=>hasSessionFeature(runtime.info,executor,preset,key);
  const native=(key:string)=>nativePermissionMode(kernel,preset,key,key==="read-only"&&!active);
  // 只在相同请求和计划状态下沿用回执，避免旧计划名在审批通过后覆盖实际只读上限。
  const actual=run?.nativeMode&&run.planActive===active?run.nativeMode:undefined;
  const nativeMode=actual??native(active?"plan":current??"");
  const labels:Record<string,string>=english
    ? {"read-only":"View only","workspace-write":"Workspace edits","danger-full-access":"Full access"}
    : {"read-only":"仅可查看","workspace-write":"工作区内修改","danger-full-access":"完全权限"};
  const restore=labels[raw.permissions?.currentValue??""]??"";
  const details:Record<string,string>=english
    ? {"read-only":"Ask before each command or edit","workspace-write":"Ask before editing outside the workspace","danger-full-access":"Run without prompts"}
    : {"read-only":"命令与修改逐次询问","workspace-write":"工作区外修改需确认","danger-full-access":"直接执行"};
  const catalog=raw.permissionCatalog;
  const options=catalog?.options.filter(option=>supported(option.value)&&(!active||option.value==="read-only")).map(option=>{
    const id=option.value,identifier=id===current?nativeMode:native(id);
    const explanation=active
      ? english?"Read-only during planning. Exit to restore "+restore:"计划模式下仅可查看，退出后恢复「"+restore+"」"
      : details[id];
    const description=[kernel?.name,identifier,explanation].filter(Boolean).join(" · ");
    return {...option,description};
  });
  const available=options?.some(option=>option.value===current);
  return {...mode,locked:mode.locked||active,
    permissions:available?mode.permissions:undefined,
    permissionCatalog:catalog&&options?{...catalog,options}:undefined,
    modeRevision:Math.max(mode.revision,run?.modeRevision??0),effectiveExecutor:kernel?.id,nativeMode};
}

export function AgentPermission({runtime}: {runtime:Runtime}) {
  const english=useGloomIntl().locale==="en-US";
  const preferences=runtime.preferences.adapter;
  const prefs=useSyncExternalStore(preferences.subscribe,preferences.getSnapshot);
  const source=useMemo(()=>{
    let prior:ReturnType<typeof runtime.modes.adapter.getSnapshot>|undefined;
    let identity:string|undefined;
    let cached:ReturnType<typeof permissionProjection>;
    // 选核先于首个 token 或来自另一窗口，不能只订阅权限写入。流式正文变化无需重挂菜单。
    return {...runtime.modes.adapter,subscribe:runtime.chat.subscribe,getSnapshot(){
      const view=runtime.getView(),turn=view.turns.at(-1),mode=view.mode;
      const raw=runtime.modes.adapter.getSnapshot();
      const next=JSON.stringify([view.sessionId,view.executor,mode.plan?.active,mode.permissions?.currentValue,
        mode.locked,turn?.state,turn?.executor,turn?.nativeMode,turn?.planActive,turn?.modeRevision,turn?.approvalPrompts]);
      if(raw!==prior||next!==identity){
        cached=permissionProjection(runtime,english);
        prior=raw;
        identity=next;
      }
      return cached;
    }};
  },[runtime,english]);
  const mode=useSyncExternalStore(source.subscribe,source.getSnapshot);
  const active=mode.plan?.active===true;
  return <div className="natsum-dumps-theme flex items-center" data-testid="natsum-composer-tools"
    data-effective-executor={mode.effectiveExecutor} data-effective-permission={mode.permissions?.currentValue}
    data-plan-active={active} data-native-mode={mode.nativeMode} data-mode-revision={mode.modeRevision}>
    {prefs.values["plugin.ui-permission-presets"]!==false
      ? <ComposerPermission key={mode.sessionId+"/"+mode.effectiveExecutor+"/"+active} adapter={source}/>
      : <span>{english?"View only":"仅可查看"}</span>}
  </div>;
}
