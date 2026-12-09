# Natsum × DSH 执行器

此目录使用项目内官方 DSH `0.2.3-alpha.4`，经 `sdk-minimal` SDK JSON-RPC profile 启动原生 agent loop，再通过官方 `dsh-llm-pi-ai` 接本机 OpenAI 兼容中继。安装在 `runtime/deps/dsh`，不使用用户 DSH 会话；启动子进程前只提供临时 HOME、DSH_HOME、必要 PATH、模型和单次中继环境变量。任务结束删除临时目录。覆盖配置禁用原生持久 shell 和文件工具。启用工具的会话由 Natsum 设置 `NATSUM_KERNEL_MCP_URL`，官方 `@deepseek-ai/dsh-mcp-client` 插件在启动时通过本机 Streamable HTTP 发现目录，向 DSH 的原生 agent loop 注册 `mcp__natsum__<工具名>`。工具执行、审批和轨迹由 Natsum 处理，结果返回 DSH 发起下一轮推理。

入口 `node backend/natsum-dsh/runner.mjs`。每行输入一个 OpenAI payload，要求最后一条为纯文本 user 消息，支持 `model`、`reasoning_effort`、`max_tokens`。只发送最后一条 user 消息；之前的历史和 Natsum 系统信息由外部中继以原生消息类型合并。逐行输出 `{kind:"text"|"reasoning",text}`、`{kind:"usage",usage}`、`{kind:"done"}` 或 `{kind:"error",message}`。usage 使用 `prompt_tokens`、`completion_tokens`、`cached_tokens`、`total_tokens`（仅有依据时输出）。环境变量 `NATSUM_OPENAI_BASE_URL` 和 `NATSUM_OPENAI_API_KEY` 指向单任务本机中继；不得在参数中传入密钥。

上游 SDK 的 `session.event` 暴露持久化完整消息，内部实时 assistant-stream 不经此协议转发；因此当前文本和思考块在消息完成后输出，不是实时 token 流。中继需自行完成真实的历史合并，DSH 不会计算中继追加的历史的上下文占用。输入支持文本。图片和跨进程恢复 DSH 自有会话尚未接入。用户取消时要终止执行器进程；错误不会输出密钥或原始诊断。

依赖可用性检查：

```sh
npm ls --prefix runtime/deps/dsh --all --omit=optional
node runtime/deps/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js --version
node backend/natsum-dsh/runner.mjs --help
```

源码检出固定提交 `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`，仍为 sparse checkout；官方 npm 版本与提交关系尚未独立验证。本目录 `package.json` 和 `package-lock.json` 是恢复用依赖清单，包含 726 个锁定包条目及 npm 发布的 SHA-512 integrity；平台包 `@deepseek-ai/node-addon-system-darwin-arm64@0.1.2` 已另行下载并实际验证 SHA-512。锁文件由隔离缓存补全原有精确版本，再由 npm 补齐缺失的跨平台可选节点，原有 653 个包条目的版本没有变化。`npm ci --dry-run --offline --omit=optional` 在独立空目录与空缓存中通过，只证明依赖图和锁可被 npm 接受，并未下载及校验全部包。

若需重建，请先结束本项目正在运行的 DSH 任务，再在该目录运行 `npm ci --ignore-scripts --omit=optional --no-audit --no-fund`。npm 会按锁下载并校验包，包含此 Mac 所需的两个直接声明的 ARM 原生包；此命令不改当前 `runtime/deps/dsh`。执行器优先使用本目录重建出的 DSH；若不存在则回退到 `runtime/deps/dsh`，并从本目录查找 flock 原生包。服务层当前的已安装检测仍依赖 `runtime/deps/dsh` 的入口文件，若完全移除该目录，需同步调整服务层检测后才能从界面选择 DSH。重建会替换本目录的 `node_modules`，所以不要在 DSH 执行中运行。建议为恢复任务显式设置独立 npm 缓存和临时 HOME，不使用用户凭据或全局配置。

诊断用 `python3 backend/natsum-dsh/test-mock.py` 仅连接本机固定文本模拟服务，使用与服务层相同的受限环境和 macOS sandbox；它验证一次请求、无工具、思考强度、max_tokens、结果及用量，不调用真实模型。DSH 自身会在真实用户提示之后追加一条工作目录 user 提醒，中继必须按真实用户文本定位历史插入点，不能简单选择最后一条 user 消息。

服务层 `tests/executor-tool-roundtrip.py` 已用真实 DSH 内核、临时工作区和模拟模型验证三次推理请求、一次写入审批，以及 `read_file` 和 `write_file` 的结果回传。记录见 `reports/agent-browser/executor-roundtrip.jsonl`。真实模型的验收状态以主项目的记录为准。
