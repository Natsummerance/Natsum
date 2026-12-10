# natsum-tools 内置组件来源

Natsum 内置工具模块（浏览器控制与 Computer Use）复用以下上游项目，未自造轮子：

## @playwright/mcp 0.0.86 — 浏览器控制
- 来源：https://github.com/microsoft/playwright-mcp （Microsoft）
- 许可：Apache License 2.0（node_modules/@playwright/mcp/LICENSE）
- 用法：`backend/natsum-tools/browser-server.mjs` 经其库接口 `createConnection()`
  在进程内创建无头 Chromium 浏览器上下文，以与 pi-web 相同的无会话
  streamable-http 形态暴露 browser_* 工具。浏览器二进制使用 playwright
  缓存的 chromium-headless-shell；`NATSUM_BROWSER_CHANNEL=chrome` 时改用系统 Chrome。

## anthropic-quickstarts/computer-use-demo — Computer Use 语义参照
- 来源：https://github.com/anthropics/anthropic-quickstarts/tree/main/computer-use-demo
- 许可：MIT（Copyright 2024 Anthropic, PBC.）
- 用法：`backend/natsum-tools/computer-use.mjs` 参照其「截屏＋坐标动作」工具语义
  （screenshot / click / type / key / scroll），实现仅用 macOS 系统自带组件：
  `screencapture` 截屏、`osascript`(JXA)+CoreGraphics CGEvent 点击与滚动、
  System Events 键入与按键。坐标为截图像素，内部按主屏缩放换算回全局点坐标。

## @modelcontextprotocol/sdk — MCP 传输
- 来源：frontend/gloom-app 既有锁文件安装（经 backend/natsum-mcp/sdk.mjs 引用），
  未新增安装；许可 Apache-2.0。

## dsh 官方 web 后端（dsh 内核原生搜索/抓取）
- `@deepseek-ai/dsh-web-fetch-http`、`@deepseek-ai/dsh-tool-web`、`@deepseek-ai/dsh-web`：
  DeepSeek Harness 官方包（backend/natsum-dsh/node_modules），MIT 系上游；
  `backend/natsum-dsh/natsum-web-search.mjs` 为 Natsum 自有免钥搜索 provider，
  复用 backend/natsum-mcp/pi-web/dsh 内已评审的 DSH 搜索引擎实现。