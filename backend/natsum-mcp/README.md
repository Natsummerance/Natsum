# Natsum 本机 MCP

## 行为与验收约定

本机 MCP 列表、激活状态和工具目录由 `backend/natsum-service/mcp_bridge.py` 的 McpBridge 独占。Web 端 `natsum-mcp.tsx` 在 Gloom 原生 McpServerList 里显示服务状态。打开设置只读目录。点击内置示例的开关才创建进程。对于文件声明的服务，先显示配置摘要、超时和许可范围，用户确认后再发起启用。切换时等待服务端返回结果，界面不提前变更在线状态。不持久化激活授权。配置有变化时下一次访问会回收旧连接，并要求使用最新摘要重新确认。

同源 POST `/natsum-files/v1/natsum/mcp` 需要 `X-Natsum-Intent: 1`，JSON 只接受 `{"op":"status"}` 或 `{"op":"enable|refresh|disable","server":"服务 ID","digest":"本次配置摘要"}`。浏览器不能传入启动命令。Web 端将异步请求串行化，卸载时丢弃未完成的显示更新。失败后只重新读取状态，不自动重发启动或工具调用。MCP 调用经模型的工具审批，按本次工作区的已启用清单进行二次查找、校验和执行。

## 使用

打开模型工作台的 MCP 设置，启用内置 `natsum-demo`，应看到 `mcp__natsum-demo__add` 和 `mcp__natsum-demo__echo`。示例完全运行在本地，只处理数字和文本。

用户管理的配置默认位于指定工作区下的 `.natsum/mcp.json`。也可向启动器指定 `--mcp-config /绝对路径/servers.json`。以下例子展示两种传输方式。请替换为自己已审核的程序和服务地址。

```json
{
  "mcpServers": {
    "documents": {
      "type": "stdio",
      "command": "/absolute/path/to/node",
      "args": ["/absolute/path/to/server.mjs"],
      "tools": ["search"],
      "timeoutMs": 30000
    },
    "local": {
      "type": "http",
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

配置支持 32 项，服务名使用 1 到 32 个英文字母、数字、单个下划线或短横线，以字母或数字开头。保留名称 `natsum-demo`。可选 `tools` 是原始工具名白名单，省略则公开该服务允许模型调用的全部普通工具。超时范围为 1 到 300 秒，初始化最多 12 秒。仅支持 stdio 和回环 Streamable HTTP，禁止重定向。请勿在参数中放凭据，启用前会显示命令。浏览器配置不支持注入凭据或环境变量。

stdio 使用当前工作区作为启动目录，临时 HOME 和受限的环境变量。macOS 还会复用 Natsum 子进程沙盒，仅允许本机连接，禁止访问常见的私人客户端状态目录。用户启用的外部程序仍可能操作其有权限访问的文件，务必先检查可执行文件和参数。配置摘要锁定的是解析后的定义，不能校验外部程序内容是否有变。退出、停用、取消与超时触发本项目拥有的连接和进程组清理，已在其他服务端发生的副作用无法由客户端撤销。

## 实现与测试

SDK 由 Gloom 副本的 `@modelcontextprotocol/sdk` 1.29.0 和 Ajv 提供。工具描述、模型可见性、MCP Apps 元数据和超时函数直接复用 [Gloom 副本](gloom/SOURCE.json)。Node 24 直接加载本地 TypeScript，未引入全局模块。模型仅接收文本、资源文本和结构化 JSON，二进制数据会提示不支持。当前未启用远程 OAuth、MCP Apps 网页渲染或需要 Tasks 扩展的工具。

在 Natsum 根目录执行 `python3 backend/natsum-service/test_mcp_bridge.py -v`。四组隔离测试检查默认停用、stdio/HTTP 真实 SDK 往返、工具可见性、输入校验、配置变更、句柄回收、取消和超时。使用独立临时目录及示例进程，不调用模型或外部 MCP。
