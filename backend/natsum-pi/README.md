# Pi 执行器

此项目使用 [固定修订](upstream/snapshot.json) 中的 Pi `runAgentLoop`。使用 `node backend/natsum-pi/build.mjs` 构建独立入口 `dist/main.mjs`。

在 Natsum 中选择 Pi，开启当前会话允许的工具。Pi 持有本轮上下文，解析真实模型回复中的工具请求，校验参数、调度工具、把结果加入对话，再决定何时提交下一轮模型请求。Pi 将只读文件工具标为可并行。含写入、MCP 或委派的工具批次由 Pi 串行调度。一次委派仍可由 Natsum 并行运行多个子代理。

模型传输与权限由 Natsum 提供。Python 收到 Pi 的每次模型请求才向 oMLX 请求一次，沿用当前模型、思考档和总步骤预算；传回界面的 token 用量来自服务端。Pi 请宿主执行工具时，宿主按最近一次真实模型响应锁定调用 ID、名字和原始参数，按工作区权限、审批及既有策略执行。子进程只拿到工具声明和结果。本轮取消会传递给模型连接、审批等待、子代理和 Pi 子进程。

纯文本会话使用同一个原版循环和文本流接口。跨聊天轮次的消息恢复使用 Natsum 聊天历史，Pi 目前每轮创建独立进程。Pi coding-agent 的扩展宿主、原生持久 Session、自动压缩仍待接入。可选的 Pi 网页工具作为 [Natsum MCP](../natsum-mcp/pi-web/README.md) 单独启用。

从项目根执行 `python3 tests/pi-kernel-proof.py`，使用固定模型实现检查一次读取、一次审批写入和最终答复；测试会禁止 Natsum 原有的整轮调度及消息续写，以验证后续调用确由 Pi 发起。
