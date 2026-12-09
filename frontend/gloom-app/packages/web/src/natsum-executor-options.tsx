import { useId } from "react";
import { SelectGroup, SelectLabel, SelectRichItem } from "../../ui/src/components/ui/select.js";

type Executor = {id: string; name: string; ready: boolean; installable?:boolean;capabilities?:Record<string,unknown>};
const nativeFeatures=[["nativeTools","内置工具"],["nativeSessionResume","会话续接"],["nativeCompaction","原生压缩"],["nativeQuestions","交互问答"]] as const;

/** Shared by Gloom's conversation executor selector and its per-model routing settings. */
export function ExecutorOptions({executors = [], autoLabel = "自动路由"}: {
  executors?: readonly Executor[];
  autoLabel?: string;
}) {
  const group = useId();
  const options = [
    {id:"auto", name:autoLabel, ready:true, installable:false, description:"根据当前模型和任务采用已保存的路由规则。"},
    {id:"model",name:"模型自主选择",ready:true,installable:false,description:"由当前模型判断任务并选择可用内核。此选项会增加一次模型请求。"},
    ...executors.map(item => ({...item, description:nativeFeatures.filter(([key])=>item.capabilities?.[key]===true).map(([,label])=>label).join(" · ")})),
  ];
  return <SelectGroup>
    <SelectLabel className="max-w-80 whitespace-normal leading-5">
      Natsum 保存会话，并按会话权限执行文件操作、MCP 和子代理工具。
    </SelectLabel>
    {options.map(option => {
      const id = group + "-" + option.id;
      return <SelectRichItem key={option.id} value={option.id} textValue={option.name}
        title={option.name} disabled={!option.ready && !option.installable} aria-label={option.name}
        aria-describedby={option.description ? id : undefined}
        titleAdornment={!option.ready && <span className="text-ui-xs text-muted-foreground">{option.installable?"首次选择时下载":"未就绪"}</span>}
        description={option.description && <span id={id} className="block max-w-80 whitespace-normal">{option.description}</span>}/>;
    })}
  </SelectGroup>;
}
