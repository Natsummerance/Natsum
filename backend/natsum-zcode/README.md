# ZCode 执行器

Natsum 从 [固定修订](../../docs/upstream-lock.json) 复用 ZCode 的 `TurnMachineImpl`、`ToolScheduler` 和 `AiSdkModelAdapter`。前端选中 ZCode 后，此执行器用原版状态机处理文本生成、工具调度、结果汇总和下一次模型请求。用户看到的思考和回答来自模型适配器的流事件。

宿主为每个工具回合提供单独的本地推理中继和临时 MCP 工具地址。工具清单来自该回合的权限，写入、修改、外部 MCP 和子代理仍经过 Natsum 的权限与审批机制。ZCode 只向给定的同源回环地址发送操作，并向原版模型适配器回传工具结果；没有提供 MCP 地址时只处理文本。工作流、用户定义、运行历史由 Natsum 按各自的存储范围管理。

入口为 `node backend/natsum-zcode/runner.mjs`。每次处理一条会话输入，用私有工作目录运行。模型、上限和思考档来自输入与本机路由。重新打包原版状态机／调度器使用 `node backend/natsum-zcode/build.mjs`，打包模型适配器使用 `node backend/natsum-zcode/build-adapter.mjs`。上游源码修订为 `82a618d43999f50b22115cfba5d602ec2c6b9e8b`。

隔离验收 `python3 tests/executor-tool-roundtrip.py zcode` 使用固定模型服务，检查三次推理请求、读取临时文件、一次审批写入和最终答案。真实 Qwen4 的既有七路文本验收记录位于 [executors.json](../../reports/qwen4-browser/executors.json)。
