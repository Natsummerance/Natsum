# Natsum 接口与能力实测报告

日期：2026-12-10 18:10（Asia/Shanghai）
被测构建：launch20 代（backend pid 51760 代际起连续多次重启后的统一构建；渲染器含本轮全部前端改动）
方式：真实任务经 `/natsum-files/v1/natsum/chat` 流式调用，逐内核写文件＋读回验证；接口直探对照。
脚本：`scripts/capability-matrix.sh`（可复跑）。

## 内核聊天（7/7 completedSuccess，err 空）

| 内核 | 工具链 | 结果 | 产物 |
| --- | --- | --- | --- |
| pi | write→read | completedSuccess | cap-pi.txt「pi ok」读回一致 |
| codex | Bash→(write) | completedSuccess | cap-codex.txt「codex ok」读回一致 |
| claude | Write→Read | completedSuccess | cap-claude.txt |
| dsh | write→read | completedSuccess | cap-dsh.txt「dsh ok」读回一致 |
| zcode | Write/native_tool | completedSuccess | cap-zcode.txt |
| opencode | write→read | completedSuccess | cap-opencode.txt「opencode ok」读回一致 |
| loop | write→read | completedSuccess | cap-loop.txt「loop ok」读回一致 |

产物经 `/v1/files/readdir` 确认存在于 `/Users/summer/Natsum Workspace`。

## 接口直探

- `POST /v1/natsum/services`（X-Natsum-Intent: 1）→ 200，返回 modelCatalog/modelPolicy/omlxBaseUrl 等配置 ✓。
- `POST /v1/natsum/kernels {"op":"list"}` → `invalid_kernel`：op 名不符当前契约（内核清单实际经 `/v1/workspace/info` 的 executors 暴露，页脚内核选择器即源于此）✓ 行为一致。
- `POST /v1/natsum/models {}` → 200 模型清单（oMLX Qwen3.8 Flash Next 等）✓。
- `POST /v1/workspace/info` → root/omlxEnabled/agentTools/executors ✓。
- `POST /v1/files/readdir` → 目录清单 ✓；read-text 未在本轮复测（历史已验）。
- `POST /v1/natsum/history`：list ✓；title/purge（intent）✓ —— fixture 会话 cap-* ×7 与 `verify-n-44593` 已全部删除，仅剩用户自有 2 个会话。注意：purge 需携带 `expectedTurnCount`＋`expectedUpdatedAt`（取自 list）才会通过；仅传 sessionId 必报 REVISION_CONFLICT（history.mjs:173 的乐观校验）。
- `POST /v1/natsum/settings` → revision 与 values ✓。

## 本轮子代理已验能力（引用）

- v4 会话帧订阅（subscribeConversationV4 / onDynamicConversationFrame）：conv-frames，单测＋活体 PONG 往返。
- getPluginReferenceCatalog 全 executor 适配：catalog-fix，5 项新测试＋全量 172 无新增失败。
- 审批/问答/终端/模式（plan/goal/workflow/team）能力位：kernelCapabilityAny 后＋菜单全显；模式切换活体验见页脚。
- 会话三点菜单手势修复、DSH 式轮尾行与状态行、插件折叠栏、统计/轨迹面板样式、Z→N 工作动画：见各子代理报告与 `/tmp/verify-*.png` 截图。

## 已知残留

- E2E 三处仍引用已删除的点赞/点踩 testid（ui-dsh-style 报告风险 1）。
- 后端尚未把粘贴图片的 base64 投影为模型 image parts（paste-fix 报告遗留 1）。

## 轨迹/统计真实内容修复（2026-12-10 18:45）

**症状**：轨迹/统计 tab 只渲染骨架（「无计时数据」「当前窗口里还没有可以测量的步骤」），或仅活体流的部分数字；模型用时/输出速度/工具用时空白、轮次卡「进行中」、轮次显示「第 0 轮」。

**根因**（对照 DSH 参照 `references/dumps` ＋ asar 提取的 `@deepseek-ai` 核心）：tab 由预构建 `dumps-client-ui-trajectory` / `dumps-experimental-client-ui-stats` 渲染，二者是 `journal(v)` 事件账本的纯折叠。Natsum 的 `dumps-host/public/transport.js` journal 只发最简事件：
1. turn 用 0-based 数组下标（DSH 1-based，turn 0 被折进 Turn 1，后续轮次少 1）。
2. `step:0` 硬编码 → 每轮折叠成单步，无逐模型调用分解。
3. `assistant/message` 打在轮末 → 模型用时/decode/TPS 含工具时间。
4. `usage(t)` 丢 `input_tokens`/`output_tokens` 回退、`cache_creation_input_tokens`（cacheWrite 硬编码 0）、全部计时字段；且无 usage 时仍返回全 0（把 0 当测量值）。
5. `reasoning` 在 snapshot 映射（natsum-native-dumps-host.tsx）与 journal 中均被丢弃。
6. `turn/end` reason 把 failed 记成 `interrupted`（应 `error`）、用户停止应 `aborted`。
7. **wire 校验要求 `time` 为 safe integer**，而 Natsum 轮次时间带小数毫秒 → `assistant/message`/`step/end`/`turn/end` 全被拒，界面只剩活体流。

**修复**（`transport.js` journal/usage/projections/follow ＋ `natsum-native-dumps-host.tsx` snapshot 补 reasoning）：
- turn/step 1-based；按 `ToolEvent.step` 真实分步（未编号工具归为单个工具步），每步 `step/start`＋`assistant/message`（工具步带 tool-call 块、末步带 reasoning＋回答）＋`step/end`。
- `push()` 时间取整（`Math.round`）以过 wire 校验。
- `usage()` 改 DSH TokenUsage 不相交语义（input−read−write、cacheWrite 回退、无数据返回 undefined）。
- `assistant/message` 打在近似模型结束时刻（total_time/generation 推导），模型用时/decode/TPS 不再含工具。
- `turn/end` reason：completed / aborted(user) / error(message)。
- 子代理分派树 `tool/ptc-dispatch`（不带 surfaceOp）；`request/header` 记 provider/model。
- 重跑 `embed-build.mjs`，同步 `natsum-web-dist` 与已安装 version 目录。

**验证**（headless Chrome → 5279，新加载读持久历史）：轨迹显示 第 1 轮 → 用户 → 助手(仅工具调用) bash{find…}/read{path} → 助手回答（多步＋工具树＋结果）；统计显示 轮行（bash ×1 / read ×1 / →289 字符、上下文 15.4K、输出 0.13K、缓存 98.80%、首 token ≥1.52s、模型 1.32s、工具 13ms、总 1.64s＋堆叠时间条）＋ 第 1 步（工具步 1.05s/13ms）＋ 第 2 步（回答步 265ms）。

**诚实边界**（后端仅有轮级数据）：多步时仅末步带 usage（中间步上下文/输出为 —）；仅首步有 firstToken（后续步 TTFT/TPS 为 —，轮 TTFT 以 ≥ 标记部分覆盖）；审批/重试/压缩未存于 LocalTurn，事件行暂空。

## 删除会话报 Unrecognized key: workspacePath（2026-12-10 19:0x）

**症状**：三点菜单删除会话 toast「Invalid params — (root): Unrecognized key: "workspacePath"」。

**根因**：删除链（preview→archive→permanentlyDelete）把 `workspacePath` 放在根级发给 tasks 服务；strict schema 的宿主/CLI 不接受根级该键（工作区身份本应由连接/闭包推断）。agent 侧对 create/resume/send 早有"省略未识别键重试"，tasks 服务代理没有。

**修复**：`packages/web/src/natsum-local-features.ts` 的 tasks/file/… 代理补同款重试——捕获 `Unrecognized key(s): "…"` 报错时省略点名的根级键重试一次（bridge 与 localValue 两条通路都覆盖，保留 this 绑定）。已重建 web 包并同步运行实例；headless 回归删除正常、无报错。

## 会话轮尾动作栏（2026-12-10 19:1x）

**目标**（对齐 DSH 截图）：轮尾＝复制、分支、用量、时间；用量采用 dumps/DSH 用量统计 UI 组件。

**改动**：
- `dumps-bridge/src/composer-performance.tsx` 导出 `UsagePill`/`ActivityPill`/`ElapsedPill` 与 `dumpsStatsTranslate`（ComposerStatsPills 即 DSH 用量统计组件，database 图标＋「用量 N tok · 缓存命中 M%」）。
- `ui/src/NatsumIntegration.tsx` 增加 `turnUsagePill?(turnId)=>ReactNode`。
- `ui/src/v4/ConversationRowView.tsx` `TurnUsageInline` 优先渲染宿主 `turnUsagePill`，缺席回退安静文本。
- `web/src/natsum-offline.tsx` 注入 `turnUsagePill`：单轮 usage → TokenUsageProjection → `<UsagePill mode="detailed">`。
- 分支门放宽：`ConversationTurnGroup` `canForkLatestAssistant` 由 `===true` 改 `!==false`（Natsum 行投影不写 canFork）；`natsum-chat.ts` 助手行补 `entityId`。

**验证**：轮尾 `[data-status-capsule="usage"]` 出现（DSH UsagePill 真在渲染），与复制/时间同排。分支按钮另受 `forkActionsEnabled`（runtimeReady/readOnly/availability.fork）裁决，headless 态 runtime 未全就绪时被挡；真实环境就绪即显示。点赞/点踩未恢复（此前 ui-dsh-style 已移除，用户未列入）。
