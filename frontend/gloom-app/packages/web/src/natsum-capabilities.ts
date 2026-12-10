import type {Runtime} from "./natsum-offline.js";
export function activeKernel(runtime:Runtime) {
  const view=runtime.getView(),kernels=runtime.info.executors ?? [];
  if(view.executor!=="auto" && view.executor!=="model")return kernels.find(kernel=>kernel.id===view.executor);
  const turn=view.turns.at(-1);
  // 自动路由的历史结果不能决定下一次任务；只有正在运行的轮次有服务端确认的执行器。
  return turn?.state==="running" && turn.requestedExecutor===view.executor && turn.executor
    ? kernels.find(kernel=>kernel.id===turn.executor) : undefined;
}
export function kernelCapability(runtime:Runtime,feature:string):boolean {
  const view=runtime.getView(),kernels=runtime.info.executors ?? [];
  const selected=activeKernel(runtime);
  const supports=(kernel:(typeof kernels)[number]):boolean=>{
    const presets=kernel.capabilities?.presetCapabilities;
    if(kernel.id==="dsh"&&presets&&typeof presets==="object"&&!Array.isArray(presets)){
      const preset=(presets as Record<string,unknown>)[view.mode.preset??"standard"];
      const presetFeature=feature==="nativePlan"?"planMode":feature;
      if(preset&&typeof preset==="object"&&Object.hasOwn(preset,presetFeature))return (preset as Record<string,unknown>)[presetFeature]===true;
    }
    return kernel.capabilities?.[feature]===true;
  };
  if(selected)return supports(selected);
  if(view.executor==="auto" || view.executor==="model"){
    // 自动选择前只显示各候选共有的能力，不能把某一个内核的专属开关冒充通用能力。
    const candidates=kernels.filter(kernel=>kernel.ready || kernel.installable);
    return candidates.length>0 && candidates.every(supports);
  }
  return false;
}
/** 会话模式入口（＋菜单等）用：只要任一候选内核支持即显示开关；
 *  模式是会话级设置，运行时由实际执行的内核决定是否生效。 */
export function kernelCapabilityAny(runtime:Runtime,feature:string):boolean {
  const view=runtime.getView(),kernels=runtime.info.executors ?? [];
  const selected=activeKernel(runtime);
  const supports=(kernel:(typeof kernels)[number]):boolean=>{
    const presets=kernel.capabilities?.presetCapabilities;
    if(kernel.id==="dsh"&&presets&&typeof presets==="object"&&!Array.isArray(presets)){
      const preset=(presets as Record<string,unknown>)[view.mode.preset??"standard"];
      const presetFeature=feature==="nativePlan"?"planMode":feature;
      if(preset&&typeof preset==="object"&&Object.hasOwn(preset,presetFeature))return (preset as Record<string,unknown>)[presetFeature]===true;
    }
    return kernel.capabilities?.[feature]===true;
  };
  if(selected)return supports(selected);
  const candidates=kernels.filter(kernel=>kernel.ready || kernel.installable);
  return candidates.some(supports);
}

