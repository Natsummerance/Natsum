# 9B 辅助与 Pi 预算

Natsum 复用已配置的 Qwen3.5 9B Abliterated 4bit 压缩服务，不另建推理、模型管理或 checkpoint 系统。当前模型 ID 为 `qwen3.5-9b-abliterated-4bit`，实际 checkpoint 与服务参数以宿主的 `configs/context-compaction/service.json` 为准。

## 运行边界

- 原生 Pi、DSH、Codex、OpenCode、Loop、ZCode 及可选 Claude 继续决定切点、维护上下文并提交各自 checkpoint；Natsum 只路由辅助请求和适配协议。
- 本机模型使用现有本机 Broker，默认回环端口 8014。DeekSuck 模型通过当前会员会话调用本站辅助入口，不要求另填辅助 API Key。
- 默认摘要输出 32,768 token。2,097,152 token 是分段处理容量，9B 的原生窗口为 262,144；超容量或摘要不完整时失败，不截断后冒充成功。
- 标题与压缩使用同一 Broker、互斥工作槽、内存检查和自有子进程回收流程。请求结束前释放自己的 9B 权重，不驱逐或换用聊天模型。客户端不自动下载辅助权重。
- 压缩失败不切回主模型重复总结，原始会话保留。标题失败保留已有标题；自动标题通过版本条件更新，不覆盖用户手动改名。
- 工具历史是证据，辅助服务没有可执行工具。Anthropic 工具块保留为文字证据，图像保留原会话引用标记，图像 base64 不进入摘要。原消息保持不变。

## 固定接口

| 用途 | 本机现有 Broker | 网站会员入口 |
| --- | --- | --- |
| 压缩 | `POST /v1/chat/completions` | `POST /api/harness/auxiliary/v1/chat/completions` |
| 标题 | `POST /v1/auxiliary/title` | `POST /api/harness/auxiliary/title` |
| 安全辅助元数据 | `/status`、`/v1/models` | `GET /api/harness/auxiliary` |

压缩采用 OpenAI Chat 消息格式，固定辅助模型 ID，保留原 SSE 与 usage。Natsum 中间层将原生 Responses、Messages 请求转为摘要证据并返回相应原生终态；不会凭空产生标题用量。标题请求为 `{"text":"首条消息"}`，返回 `{"title":"标题或 null","model":"辅助模型 ID"}`。

网站入口要求有效会员会话和 CSRF；原生客户端沿用已绑定账号的凭据。服务器不接受客户端指定模型路径、外部服务地址或 worker。压缩请求最多 32 MiB，标题正文最多 64 KiB、文本最多 4,096 字符。辅助调用有并发限制，忙碌时返回 429；请求、SSE 及断线后仍未结束的自有标题任务都纳入网站现有生命周期统计，更新工具不会误判为空闲。入口不建立聊天文本记录。

## Pi 对齐

`backend/natsum-service/pi_config.py` 只投影 Pi 模型与端点、窗口、输出预算和默认思考档位，不返回 API Key、headers 或聊天。网站模型目录复用同一个读取器，按模型 ID 对齐本站对应的本机模型。

`settings.max_tokens` 与 Splash 默认输出是生成默认值。匹配 Pi 后，输出采用 Pi `maxTokens`，只按真实物理窗口和明确 `hardMaxOutputTokens` 限制；原默认值另记为 `backendDefaultOutputTokens`，物理窗口另记为 `backendContextWindow`。再次应用设置也不覆盖这两个原始数值。不修改 oMLX／Splash 全局设置。

当前只读核对值：

| 模型 | Pi 客户端窗口 | Pi 输出预算 | 后端物理窗口 | 后端默认输出 |
| --- | ---: | ---: | ---: | ---: |
| 三款 Qwen4 35B | 486,400 | 262,144 | 1,048,576 | 131,072 |
| Flash Next | 258,048 | 129,024 | 262,144 | 65,536 |

后续以实际配置与支持档位为准。上表不是满窗口压力测试结果。

这些是模型服务的客户端预算；所选内核自身仍可能有更低的原生限制。例如本机可选 Claude Code 2.1.337 在收到 262,144 输出配置后，实际发送的原生请求上限为 128,000。Natsum 保留该原生上限，不在传输层把内核明确缩小的请求强行抬高。Codex、Pi 与 DSH 的隔离 HTTP 夹具已验证相应高输出预算字段，夹具只返回短文本，没有实际生成大量 token。

## 来源和验证

- 原有辅助实现：`projects/context-compactor`、`configs/deeksuck/chat_title_worker.py`；网站直接代理同一现有 Broker。
- Pi／DSH 压缩扩展来源与保留原件哈希：[compaction-source-lock.json](compaction-source-lock.json)。
- Natsum 原生 HTTP 与协议验证：[test_auxiliary.py](../backend/natsum-service/test_auxiliary.py)。测试只连接隔离 fake Broker／WebsiteSession，不向真实 8014 POST，不加载 9B。
- 网站入口、同账号鉴权、预算安全投影与生命周期使用独立合成账号及 HTTP fixture 验证；这些测试不等于真实模型质量或满窗口并发验收。
