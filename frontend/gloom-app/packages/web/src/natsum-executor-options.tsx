import { useId } from "react";
import { SelectGroup, SelectLabel, SelectRichItem } from "../../ui/src/components/ui/select.js";

type Executor = {id: string; name: string; ready: boolean; installable?:boolean};

const descriptions: Readonly<Record<string, string>> = {
  pi: "Pi agent-core 的 Agent Loop 发起工具调用，收到结果后继续下一轮。",
  codex: "Codex CLI 的临时 exec 会话使用 Responses，通过本轮 MCP 调用工具。",
  dsh: "运行 DSH 的 sdk-minimal 会话，通过 SDK 的 JSON-RPC 接收回复。",
  opencode: "运行 OpenCode 的独立 run 进程，读取它的 JSON 事件。",
  claude: "Claude Agent SDK 的 query 使用 Messages，通过本轮 MCP 调用工具。",
  loop: "运行 Loop CLI 的单次打印模式，读取 stream-json 事件。",
  zcode: "使用 ZCode 的 TurnMachine 和 AI SDK 模型适配器处理单轮请求。",
};

/** Shared by Gloom's conversation executor selector and its per-model routing settings. */
export function ExecutorOptions({executors = [], autoLabel = "自动路由"}: {
  executors?: readonly Executor[];
  autoLabel?: string;
}) {
  const group = useId();
  const options = [
    {id:"auto", name:autoLabel, ready:true, installable:false, description:"根据当前模型和任务采用已保存的路由规则。"},
    {id:"model",name:"模型自主选择",ready:true,installable:false,description:"由当前模型先判断任务，再选择七个内核之一。此选项会增加一次模型请求。"},
    ...executors.map(item => ({...item, description:descriptions[item.id]})),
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
