# Natsum 0.2.9 本机验收

2026-12-12 · macOS arm64 · 构建 21 · 运行目录标识 `b9a8655f9e`

本机已安装并打开 `/Applications/Natsum.app`。替换前检查了活动任务、队列和待审批数，均为零。新进程、窗口、签名、图标、健康检查、项目新增与删除接口均正常。正在运行的 native_details、native_services、native_projection、runs、service、original-local-services 和 Codex 启动脚本已逐字节比对源码。未对外发布。

## Pocket

用户在 iPhone Safari 重新打开 https://ai.iphone5.cn/natsum/ 后确认已经进入对话框。公网未登录访问由网关返回带登录表单的 401 页面。Mac WebKit 已单独确认该页能显示。原先的公网 403 没有稳定复现，无法把当时的响应归因于单一原因。

- 网站按账号分流。管理员使用本机入口，普通账号进入自己的在线设备，没有设备则回到网站设备选择。普通账号直接请求管理员的本机工作区仍然被拒绝。
- 修正 Pocket 子路径下的静态资源、动态导入和工作线程加载，兼容旧版绝对资源路径。修复首次使用时用户 ID 类型不符的问题。并发资源请求共用同一会话短时间内的 Core 用户查询，减少上游异常。每次仍校验网站会话和设备归属，外部角色变化最多可能延迟约 2 秒。
- 使用临时 New API 用户和隔离工作区，在手机尺寸 Chromium 及 Mac WebKit 分别用两类账号完成登录和进入对话页。普通账号使用真实 Chisel 隧道，验证项目增删和切换 oMLX 后撤销设备连接。管理员通过浏览器页面调用 Pocket 接口，经本机 Pi 和 oMLX 读出随机文件内容，验证回复入库及运行事件。未在用户的正式会话提交消息，未进行付费模型推理。

## 长任务

真实模型为本机 oMLX 的 `Qwen4-35B-A3B-SC117-UD-Q4_K_XL`。在临时工作区发起任务，收到首帧后断开，排入后续任务，再连接运行事件，逐轮检查随机值和会话保存。OpenCode 首次验收未放行测试文件读取，限定验收授权至临时目标文件后复测通过。

| 内核 | 正确并保存 | 用时（秒） |
| --- | --- | --- |
| Pi | 12/12 | 16.7 |
| DSH | 12/12 | 29.0 |
| Codex | 12/12 | 21.1 |
| Loop | 12/12 | 10.2 |
| Claude Code | 12/12 | 26.3 |
| OpenCode | 12/12 | 19.4 |
| ZCode | 12/12 | 59.5 |

ZCode 另一次持续 112 秒，40 轮全部正确并保存。Pi 单次任务沿依赖链读完 48 个文件，22.7 秒返回正确终点值。上述测试未覆盖数小时连续运行、整机重启或任意内核崩溃后的无损恢复。

## 0.2.8 遗留的 22 项

用上一版报告中的 22 个确切方法名查询新版已安装服务的 `runtime.describe`，七个内核各有 172 个 Agent 入口，22 项均在其中。ZCode 保留原生实现，其他内核通过 Gloom 原宿主和本机会话数据适配。下面区分验证深度。

| 序号 | 接口 | 功能和证据 |
| --- | --- | --- |
| 1 | syncDynamicWorkflowUserMode | 原宿主模式同步调用通过 |
| 2 | conversationWorkflowRunEventsV4 | 工作流事件和分页 |
| 3 | conversationWorkflowRunArtifactsV4 | 列出该次运行记录的产物 |
| 4 | conversationWorkflowRunArtifactDataV4 | 读取结构化数据 |
| 5 | conversationWorkflowRunArtifactReadV4 | 按版本读回内容并与回复核对 |
| 6 | conversationWorkflowRunWorkspaceV4 | 查询运行节点 |
| 7 | conversationWorkflowRunNodeResultV4 | 核对每个节点结果与状态 |
| 8 | backgroundBashOutputV4 | 按工具 ID 读取已记录的命令输出，Codex 实测 |
| 9 | conversationFileChangesV4 | 按轮查询文件和补丁，前端折叠卡片可展开 |
| 10 | conversationFileRewindPreviewV4 | 检查改动前后摘要，实测识别外部改动。只做预览 |
| 11 | conversationInputPredictionV4 | 根据会话内重复输入给建议，测试无匹配时抑制提示。未使用预测模型 |
| 12 | getPluginMentionItems | 复用宿主插件入口，未逐插件验证 |
| 13 | onDynamicOffPeakLifecycle | 原宿主事件订阅、轮询和取消通过 |
| 14 | controlOffPeakExecutionV4 | 转交原宿主，未验证真实低峰配额调度 |
| 15 | hasActiveCuaOperationTurn | 实测原宿主返回布尔状态，未验证实际电脑操作 |
| 16 | readSessionDebug | 按真实请求轮次读取模型耗时、用量和缓存 |
| 17 | respondSessionRuntimePreferences | 原宿主请求响应通道，未逐内核触发动态回调 |
| 18 | onDynamicProviderRuntimeHeadersRequest | 宿主订阅通过，未验证真实供应商换票 |
| 19 | onDynamicSessionRuntimePreferencesRequest | 宿主订阅、轮询和取消通过 |
| 20 | onDynamicRemoteConversationTelemetry | 真实 Pocket 任务触发本机步骤及完成事件 |
| 21 | setConnectionFlowStateV4 | 验证拥塞、恢复和关闭状态 |
| 22 | disposeAll | 验证释放空闲资源路径，保留活动任务 |

六个非 ZCode 内核已分别在真实代码任务中修复函数，核对语法树、工作流步骤、结果、产物、调试轮次、文件变更和回退冲突。工作流步骤由验收客户端提供。文件预览依赖可识别的编辑事件和检查点，不推断旧历史、二进制改动或任意 Shell 写入。未逐项实测每种原生内部工作流和插件。

## 回归与边界

- 服务回归 100 项、网站 18 项、浏览器界面 14 项通过。类型与架构检查通过。部分 Python 测试退出时产生资源关闭警告。浏览器历史展示采用隔离样本。
- 对照 `docs/service-interface-coverage.json`，七个内核的 Agent 同名缺项均为零。另有 [0.2.8 记录](natsum-0.2.8-integration.md) 的 109 项非 Agent 同名 HTTP 差异，分别涉及 50 个桌面扩展及插件入口、3 个登录与模型选择入口、56 个原站统计及商业服务入口。部分走 Electron、前端或 DeekSuck 的不同接口。尚未证明所有第三方插件、低峰服务、外部订阅和加速卡功能等价。
- 可复用验收在 `tests/native-live-resume.py`、`tests/live-pocket.py`、`tests/pocket-browser.cjs`、`tests/projects-browser.cjs` 和 `tests/test_native_services.py`。测试只使用临时账号、文件和会话。
