# Pi 执行器

桌面会话通过 [native-runner.mjs](native-runner.mjs) 启动 Pi coding-agent CLI 的 RPC 模式。Pi 管理工具、扩展、原生会话、执行中引导和上下文压缩。Natsum 负责工作区、权限预览、模型路由和界面事件。

工作区中的 Markdown 技能和提示词模板交由 Pi 原生加载和展开。项目扩展、设置与 MCP 服务需在本机完全访问会话内通过 /trust on 批准，/trust off 可撤销。选择由当前 Pi 的 ProjectTrustStore 保存。变更后适配器重新连接当前原生会话。Pocket 和受限会话保留静态技能与模板，不执行项目扩展。

Pi 在启动时使用 --offline，不自动安装缺失的软件包。扩展命令调用模型时等到 agent_settled 后才结束本轮。只返回本地通知的命令不加入后续模型历史。

每个工作区和会话使用自己的原生目录。服务重新启动后按 `session.json` 中记录的路径恢复原生 JSONL。路径检查和写入预览由 [permission-extension.ts](permission-extension.ts) 处理。联网工具由 [pi-web](../natsum-mcp/pi-web/extension.ts) 原生注册，其他 MCP 服务通过该会话的 `mcp.json` 接入。

[compaction-extension.ts](compaction-extension.ts) 将 Pi 原生摘要请求交给 Natsum 的本机 9B 服务。失败或取消会保留完整原始分支。主对话继续使用所选供应商的模型协议和思考档位。

没有桌面会话上下文的旧调用仍走 [固定修订](upstream/snapshot.json) 的独立 Pi `runAgentLoop`。在仓库根目录执行 `node backend/natsum-pi/build.mjs` 可从源码重建兼容入口 `dist/main.mjs`。修改 CLI 适配器或扩展后，需要重新启动对应常驻进程。

运行 `python3 tests/pi-kernel-proof.py` 可通过本机隔离 HTTP 对端验证原生 `read`、`write`、写入前审批、三次模型请求和最终用量。运行 `python3 tests/test_native_auxiliary.py NativeAuxiliary.test_pi NativeAuxiliary.test_pi_auxiliary_failure` 可检查手动压缩、摘要失败和冷启动恢复。这些测试使用实际 Pi 进程和临时账本，模型回复由测试对端提供。
