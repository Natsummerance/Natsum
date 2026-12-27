# Natsum × DSH 执行器

项目在 `runtime/deps/dsh` 使用官方 DSH `0.2.3-alpha.4`。执行器用 `--profile sdk` 启动原生会话，加载标准、PTC、极简和 Cordis 预设，保留各预设的工具和权限。模型流量经本机中继发往所选供应商。每个工作区使用 Natsum 单独管理的 DSH 数据目录，不读取用户在原版 DSH 中的历史。

入口为 `node backend/natsum-dsh/runner.mjs`。每行输入一轮请求，`messages` 最后一条为用户正文，`runtime` 指定会话、工作区与权限。对话由 DSH 保存在自己的会话记录中，重开时通过 `session/resume` 恢复。来自 Web 的分支沿用 Session Controller 已持有的写入通道。中断调用原生 `session.cancel`，不关闭同进程的其他会话。

当所选模型明确声明支持视觉输入时，`nativeImages` 中的图片通过 SDK 的 `session/query` 或 Session Controller 的 `session.prompt` 提交。DSH 会解码并规范化图片，模型接收的格式可能变为 WebP。原图保留在 Natsum 消息附件中。对未声明视觉能力的模型，图片按本轮只读文件提供。不同内核的附件投递和 HTTP 请求可用 `tests/test_native_image_turns.py` 验证。

上游 SDK 在 `session.event` 中提供完整的助手消息，正文和思考按消息完成时点输出。工具、子任务、权限和用量事件按各自的原生时序转发。执行器从环境变量 `NATSUM_OPENAI_BASE_URL` 和 `NATSUM_OPENAI_API_KEY` 读取本机中继地址与凭据，命令行参数不包含密钥。

依赖可用性检查：

```sh
npm ls --prefix runtime/deps/dsh sharp @img/sharp-darwin-arm64 @img/sharp-libvips-darwin-arm64
node runtime/deps/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js --version
node backend/natsum-dsh/runner.mjs --help
```

源码检出固定提交 `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`，仍为 sparse checkout；官方 npm 版本与提交关系尚未独立验证。本目录 `package.json` 和 `package-lock.json` 是恢复用依赖清单，包含 726 个锁定包条目及 npm 发布的 SHA-512 integrity；平台包 `@deepseek-ai/node-addon-system-darwin-arm64@0.1.2` 已另行下载并实际验证 SHA-512。锁文件由隔离缓存补全原有精确版本，再由 npm 补齐缺失的跨平台可选节点，原有 653 个包条目的版本没有变化。`npm ci --dry-run --offline --omit=optional` 在独立空目录与空缓存中通过，只证明依赖图和锁可被 npm 接受，并未下载及校验全部包。

### Apple Silicon 图片依赖

在全新源码目录下使用 Node 24，从项目根运行以下命令。已有 DSH 运行目录时请改用独立检出目录，`npm ci` 会重建依赖目录。

```sh
mkdir -p runtime/deps/dsh
cp backend/natsum-dsh/package.json backend/natsum-dsh/package-lock.json runtime/deps/dsh/
npm ci --prefix runtime/deps/dsh --include=optional --ignore-scripts --no-audit --no-fund --cache runtime/deps/dsh/.npm-cache
python3 packaging/dsh_sharp.py
```

完整缓存可加 `--offline`。图片解码需要 sharp 0.35.5、对应的 `@img/sharp-darwin-arm64` 和 `@img/sharp-libvips-darwin-arm64` 1.3.4。npm 按锁校验包的 SHA-512，打包器再按 `docs/dsh-sharp-darwin-arm64.json` 核对文件和许可。复用已安装的 Electron 外壳时，只在暂存副本补入缺少的文件。若已有文件版本不同，请重建内核归档。

诊断用 `python3 backend/natsum-dsh/test-mock.py` 仅连接本机固定文本模拟服务，使用与服务层相同的受限环境和 macOS sandbox；它验证一次请求、无工具、思考强度、max_tokens、结果及用量，不调用真实模型。DSH 自身会在真实用户提示之后追加一条工作目录 user 提醒，中继必须按真实用户文本定位历史插入点，不能简单选择最后一条 user 消息。

服务层 `tests/executor-tool-roundtrip.py` 已用真实 DSH 内核、临时工作区和模拟模型验证三次推理请求、一次写入审批，以及 `read_file` 和 `write_file` 的结果回传。记录见 `reports/agent-browser/executor-roundtrip.jsonl`。真实模型的验收状态以主项目的记录为准。
