# Natsum 的 Gloom 工作流

本机工作台有两个入口。「顺序步骤」在当前聊天里依次运行 1–8 条提示。「Gloom 工作流库」可编辑、导入和导出原版 `.dwf.ts`，使用原 Gloom 的定义卡、元数据编辑器、因果图、运行时间线和事件归并器。定义检查、参数默认值及验证来自 Gloom 源码，类型检查、静态分析、降级编译、执行调度和事件来自本项目的 ZCode 副本。固定来源与许可见 [SOURCE.json](SOURCE.json)、[ZCODE-LICENSE](ZCODE-LICENSE) 和 [Gloom 许可](../../frontend/gloom-app/LICENSE)。

## 在工作台使用

1. 在聊天列右上角打开「工作区工具」，进入「工作流 → Gloom 工作流库」。载入示例，或者导入 [双角色审阅](../../examples/workflows/review.dwf.ts)、[只读命令统计行数](../../examples/workflows/line-count.dwf.ts)。导入、检查和保存定义不会运行脚本或请求模型。
2. 检查定义，查看参数、阶段和角色。参数以 JSON 输入，未提供的值按原定义处理。需要 `files.*`、`git.*` 或发布文件时，面板会要求确认直接读取当前工作区。带 `world.run` 的脚本还会列出声明的只读命令，每次启动单独勾选。角色的工具审批继续使用当前聊天的权限。
3. 点击「运行已检查的定义」。不同角色有独立消息历史和系统提示。角色可以传递结果、请求类型化 JSON，在校验失败时由原调度器要求修复。当前共享的本地聊天同一时间只运行一个模型步骤。文件或命令工作流没有模型步骤时无需选择模型。
4. 面板展示运行时间线、图表、表格、指标、看板、报告、返回值和可下载的 Markdown／文件产物。切换面板后仍可回来看进度。定义、草稿及最近 24 次运行保存在当前浏览器此工作区的 IndexedDB。重要定义请导出。页面刷新、关闭或工作流进程重启后，没有继续推理或重发步骤的机制，记录会标记中断。

## 宿主接口和边界

`node backend/natsum-workflow/build.mjs` 复用本项目 Gloom 已安装的依赖编译执行器，无网络安装。macOS 上使用支持 `process.execve` 及 Node 权限模型的 Node 24。运行入口是 `node backend/natsum-workflow/runner.mjs`。先用 `op: "inspect"` 获取原版诊断、元数据、因果图和脚本摘要。通过 `op: "start"` 运行静态检查通过且摘要一致的 `templateId: "gloom-dwf-v1"`，或用 `sequential-v1` 启动快捷步骤。

所有命令以 stdin/stdout 单行 JSON 传输，`id` 是幂等键。宿主针对 `model_request` 发送 `resolve` 或 `reject`，`poll` 读取进度，`cancel` 中止当前运行。工作流不自行连接任何模型端点。停止时，前端会取消本流程拥有的聊天轮次。实际模型服务是否已结束计算以模型服务状态为准。

本地服务注入工作区及会话权限，不接收外部指定的目录。脚本进程不能自由读写文件或联网。由父进程处理经确认的工作区读取、Git 查询和命令。命令名必须在编译时固定，且属于宿主允许的四个只读工具（`pwd`、`wc`、`head`、`tail`），参数另行校验。没有 shell、管道或重定向。发布 Markdown 最大 256 KiB，发布既有文件最大 1 MiB。产物由用户点击下载，编辑工作区仍需通过常规会话工具。代码未接入远程 Gloom 账户、跨设备同步、执行中补写 `hole`、逐角色网络搜索预算或崩溃后重放。项目库当前存于浏览器，不扫描用户家目录。

隔离验收可执行 `node --test backend/natsum-workflow/test-runner.mjs backend/natsum-workflow/workspace-io.test.mjs backend/natsum-workflow/workflow-run-command.test.mjs`。测试只创建临时文件并模拟角色回答，不连接模型。
