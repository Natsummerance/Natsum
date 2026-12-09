import type {Runtime} from "./natsum-offline.js";
export function kernelCapability(runtime:Runtime,feature:string):boolean {
  const view=runtime.getView(),kernels=runtime.info.executors ?? [];
  if(view.executor==="auto" || view.executor==="model"){
    // 自动选择前只显示各候选共有的能力，不能把某一个内核的专属开关冒充通用能力。
    const candidates=kernels.filter(kernel=>kernel.ready || kernel.installable);
    return candidates.length>0 && candidates.every(kernel=>kernel.capabilities?.[feature]===true);
  }
  return kernels.find(kernel=>kernel.id===view.executor)?.capabilities?.[feature]===true;
}

