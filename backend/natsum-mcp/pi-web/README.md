# Pi 网页工具

在 Natsum 根目录执行 `node backend/natsum-mcp/pi-web/server.mjs --serve`，启动仅接受本机原生 MCP 客户端连接的 HTTP 服务。把 [示例](../../../examples/mcp/pi-web.json) 的 `pi-web` 项合并到所选工作区的 `.natsum/mcp.json`，打开「设置 → MCP」，核对地址后启用。可用数字参数指定端口，并同步修改示例地址。停止运行服务使用 Ctrl+C。

搜索和读取网页复用 Pi 已登记的两个免密钥工具，独立副本及上游修订见 [SOURCE.json](SOURCE.json)。读取正文返回 Markdown，网页内容由原组件标记为外部资料。查询或网址只在模型实际调用对应已启用工具时发送。两种工具按现有 MCP 审批设置执行。公开站点限流、验证页面和服务不可达均可能影响结果。

Dumps 的只读 provider 目录按照已启用 MCP 工具的实际声明显示 `search` 与 `fetch`，其中任一项都可单独授权。打开目录只查询 Natsum 本地服务。此目录不访问 Pi 的设置、登录信息或聊天，也不会启动服务。选择模型工具继续沿用 Natsum 的 MCP 路由。
