# Natsum Loop 适配

此入口使用本项目独立的官方 Loop CLI v0.7.1；源代码固定于
`upstream/loop` commit `9eb790bdab337c2420172280378364fdb35ded5c`。
发行包为 `loop-aarch64-apple-darwin.tar.gz`，官方 SHA-256 为
`fb39691f156824d045a73ce74ee6a6a5523c5fdd8b633563a59c5d92169d260f`。
可在项目根目录核对：

```sh
shasum -a 256 runtime/deps/loop/loop-v0.7.1-darwin-arm64.tar.gz
runtime/deps/loop/loop-aarch64-apple-darwin/loop --version
runtime/deps/loop/loop-aarch64-apple-darwin/loop --help
python3 backend/natsum-loop/main.py --version
python3 backend/natsum-loop/main.py --help
```

调用：`python3 backend/natsum-loop/main.py`，stdin 单行输入 OpenAI 风格
`{model,messages,reasoning_effort,max_tokens?,stream:true,stream_options}`，
stdout 输出 `{kind:'text'|'reasoning',text}`、`{kind:'usage',usage}`、
`{kind:'done'}` 或 `{kind:'error',message}`，逐行刷新。它只向 Loop 的
`--print` 传最后一条 user 文本；其余历史和系统消息必须由 Natsum 的单任务
中继恢复。支持字符串内容或仅含 text/input_text 块的数组，不支持图像。
输入文本会作为进程参数短暂可见，暂不适用于不能出现在本机进程列表的内容。

设置 `NATSUM_OPENAI_BASE_URL=http://127.0.0.1:PORT/v1` 和
`NATSUM_OPENAI_API_KEY`。每任务在项目 `runtime/deps/loop` 下创建独立临时
HOME、工作目录及固定模型配置，退出清理。Loop 从临时目录取得模型登记。usage 将 Loop 原生的
`input_tokens`、`output_tokens` 映射为 `prompt_tokens`、`completion_tokens`，
`total_tokens` 保留原值。Loop 的 total 语义是最新请求后的上下文大小，未必等于
前两者之和；不虚构用量。

工具会话由 Natsum 提供临时的 `NATSUM_KERNEL_MCP_URL`。适配器将它登记在该任务的 `mcpServers.natsum`，Loop 通过原生 Streamable HTTP 客户端发现 `mcp__natsum__<工具名>`、执行调用并把结果送回模型。已知内置工具显式拒绝，Web 与追踪关闭。Natsum 的中继只投影本次会话的目录，宿主负责文件范围、写入审批和取消。独立启动的执行器仍依赖调用方提供系统沙箱。

`tests/executor-tool-roundtrip.py` 已用真实 Loop CLI 和模拟模型验证三步推理、一项写入审批、`read_file` 结果回传和 `write_file` 落盘。记录见 `reports/agent-browser/executor-roundtrip.jsonl`。
