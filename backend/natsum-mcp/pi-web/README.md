# Pi 网页工具

七个 Natsum 原生内核会自动连接会话自有的网页 MCP 服务，直接复用本目录的免 Key 搜索与网页读取实现。服务随原生会话保留，结束单轮对话不会撤销后台工具连接。Claude 通过原生 ToolSearch 发现，OpenCode 通过原生 Code Mode 的 search/execute 使用，其他内核沿用各自 MCP 目录；这些内置工具不要求重复添加到手动 MCP 列表。Pi 的只读与计划模式仍可使用这两个只读网页工具。

搜索仅使用公开搜索结果页（Bing、DuckDuckGo、360），不依赖 AnySearch、Exa 或 Firecrawl 托管 API/MCP。网页正文由本地解析器读取。

搜索引擎全体失败时返回工具错误和原始原因，不把网络失败当成没有相关事实。公开站点验证、限流、结果质量与可达性仍取决于站点。这里不提供原 CLI 账号专属的云端搜索或托管浏览器。

在 Natsum 根目录执行 `node backend/natsum-mcp/pi-web/server.mjs --serve`，启动仅接受本机原生 MCP 客户端连接的 HTTP 服务。把 [示例](../../../examples/mcp/pi-web.json) 的 `pi-web` 项合并到所选工作区的 `.natsum/mcp.json`，打开「设置 → MCP」，核对地址后启用。可用数字参数指定端口，并同步修改示例地址。停止运行服务使用 Ctrl+C。

搜索和读取网页复用 Pi 已登记的两个免密钥工具，独立副本及上游修订见 [SOURCE.json](SOURCE.json)。读取正文返回 Markdown，网页内容由原组件标记为外部资料。查询或网址只在模型实际调用对应已启用工具时发送。两种工具按现有 MCP 审批设置执行。公开站点限流、验证页面和服务不可达均可能影响结果。

Dumps 的只读 provider 目录按照已启用 MCP 工具的实际声明显示 `search` 与 `fetch`，其中任一项都可单独授权。打开目录只查询 Natsum 本地服务。此目录不访问 Pi 的设置、登录信息或聊天，也不会启动服务。选择模型工具继续沿用 Natsum 的 MCP 路由。
