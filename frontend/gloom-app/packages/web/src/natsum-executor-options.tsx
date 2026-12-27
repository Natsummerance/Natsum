import { useGloomIntl } from "@gloom/ui";
import { SelectGroup, SelectItem, SelectLabel } from "../../ui/src/components/ui/select.js";

type Executor = {id: string; name: string; ready: boolean; installable?:boolean;capabilities?:Record<string,unknown>;description?:string};

/** Shared by Gloom's conversation executor selector and its per-model routing settings.
 *  单行紧凑选项，版式对齐模型选择下拉（SelectItem：名称＋右端对勾，未就绪内核带尾标）；
 *  说明文字不进菜单也不进触发器，后果说明交给悬浮提示与设置页。 */
export function ExecutorOptions({executors = [], autoLabel}: {
  executors?: readonly Executor[];
  autoLabel?: string;
}) {
  const english = useGloomIntl().locale === "en-US";
  const render = (option: Executor) => (
    <SelectItem key={option.id} value={option.id} textValue={option.name}
      disabled={!option.ready && !option.installable} aria-label={option.name}
      trailing={!option.ready ? <span className="text-ui-xs text-muted-foreground">{option.installable
        ? english ? "Download on first use" : "首次选择时下载"
        : english ? "Not ready" : "未就绪"}</span> : undefined}>
      {option.name}
    </SelectItem>
  );
  const routing: Executor[] = [
    {id:"auto", name:autoLabel ?? (english ? "Auto" : "自动路由"), ready:true, installable:false},
    {id:"model", name:english ? "Model choice" : "模型自主选择", ready:true, installable:false},
  ];
  return <>
    <SelectGroup>{routing.map(render)}</SelectGroup>
    <SelectGroup><SelectLabel>{english ? "Kernels" : "内核"}</SelectLabel>{executors.map(render)}</SelectGroup>
  </>;
}
