# Natsum Loop 适配

适配器使用 Loop CLI v0.7.1，源码固定在
[`9eb790bdab337c2420172280378364fdb35ded5c`](https://github.com/soketlabs/loop/tree/9eb790bdab337c2420172280378364fdb35ded5c)。
macOS 和 Linux 使用[锁定的上游程序](../../docs/desktop-assets-lock.json)，通过本机 Unix 套接字通信。
Windows x64 使用[同版源码的 Windows 构建](../../packaging/ports/loop-win32.md)，
由 `--socket -` 在进程间传递 Loop Wire 消息。这条链路不另开端口，也不依赖 WSL。
部分 Windows 管理员进程会默认用管理员组作为文件所有者。`win_runtime.py` 在创建
运行目录、锁、进程号和日志文件时指定当前用户为所有者，继承原目录的权限。
适配器会跳过已有文件，交由 Loop 检查所有者和链接并维护运行状态。

以 Apple Silicon 为例，`loop-aarch64-apple-darwin.tar.gz` 的 SHA-256 为
`fb39691f156824d045a73ce74ee6a6a5523c5fdd8b633563a59c5d92169d260f`。
可以在项目根目录运行以下核对命令。

```sh
shasum -a 256 runtime/deps/loop/loop-v0.7.1-darwin-arm64.tar.gz
runtime/deps/loop/loop-aarch64-apple-darwin/loop --version
runtime/deps/loop/loop-aarch64-apple-darwin/loop --help
python3 backend/natsum-loop/main.py --help
```

运行 `python3 backend/natsum-loop/main.py` 后，从 stdin 逐行输入 Natsum 请求
（`{model,messages,requestId?,limits?,runtime?}`）。单发模式读一行即完成一轮。
`NATSUM_NATIVE_ACTOR=1` 时进入常驻原生 actor 协议（后续行继续投递轮次，
支持 cancel/shutdown/native_request）。它启动 `loop runtime start --socket`
并以 JSON-RPC 驱动 `initialize`、`session/new|load`、`session/prompt`、
`session/compact`、`runtime/status`。stdout 输出 `{kind:'text'|'reasoning',text}`、
`{kind:'tool',...}`、`{kind:'usage',usage}`、`{kind:'native_session',sessionId}`、
`{kind:'done'}` 或 `{kind:'error',message}`，以及 `{kind:'native',executor:'loop',...}`
原始帧，逐行刷新。支持字符串内容或仅含 text/input_text 块的数组，不支持图像。

断开时，适配器报告失败的 RPC、已识别的原因以及可用的系统错误码和进程退出码。
运行 `python3 tests/test_loop_runtime_disconnect.py -v`
可在临时目录中验证原生实例锁冲突、硬链接保护和错误脱敏。此检查不调用模型。

设置 `NATSUM_OPENAI_BASE_URL=http://127.0.0.1:PORT/v1` 和
`NATSUM_OPENAI_API_KEY`。每任务使用 runtime profile 下独立的 agent 目录
（settings.json + models.json），会话状态持久化在 profile 的 session.json。
usage 来自 Loop Runtime 的 `usage` 会话更新：`input_tokens`、`output_tokens`
映射为 `prompt_tokens`、`completion_tokens`，`total_tokens` 保留原值。Loop 的
total 语义是最新请求后的上下文大小，未必等于前两者之和；不虚构用量。

工具会话由 Natsum 提供 `NATSUM_WEB_MCP_URL` / `NATSUM_KERNEL_MCP_URL`，适配器
把它们登记进该任务的 mcpServers（`natsum_web` / `natsum_host`）。Loop 通过原生
Streamable HTTP 客户端发现 `mcp__<server>__<工具名>`（如
`mcp__natsum_host__write_file`）、执行调用并把结果送回模型。权限模式跟随
`runtime.permission`/`approvalPrompts`（无确认弹窗偏好时按策略静默作答）。
Natsum 的中继只投影本次会话的目录，宿主负责文件范围、写入审批和取消。
独立启动的执行器仍依赖调用方提供系统沙箱。

工作区命令读取 Loop 的 workspace/templates 和 workspace/skills。模板参数由
原生接口展开，输入 /skill:技能名 可单独激活技能，也可在名称后附本次任务。
完全访问模式下，本机 /trust on 经明确批准后调用原生 workspace/trust，
同一入口的 /trust off 可撤销。仅激活技能和修改信任不触发模型请求。

Pocket、计划和降权会话不启动项目 hooks。已授信的纯文本技能和模板仍由
Loop 原生解析。重新启动的 Runtime 通过 LOOP_CODING_AGENT_SESSION_DIR
接回同一个 sessions.db。读取菜单不会切换进程或打断正在运行的任务。

`tests/test_loop_tool_smoke.py`（仓库根 tests/）用真实 Loop CLI、模拟模型和
kernel MCP 端点验证一轮 `write_file`+`read_file`：断言 tool 事件
（running→succeeded、真实工具名）、文件落盘、usage 与 session.json 上报。
`tests/test_native_harness.py` 覆盖其余协议面（文本轮次、内置工具、压缩、
MCP、actor、分支可见性）。历史的服务级 `tests/executor-tool-roundtrip.py`
记录见 `reports/agent-browser/executor-roundtrip.jsonl`。
