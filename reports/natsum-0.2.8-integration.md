# Natsum 0.2.8 本机验收和剩余接口

2026-12-12 · macOS arm64 · 构建 20 · 运行目录标识 `091e197c71`

已替换 `/Applications/Natsum.app`。桌面端采用 Electron 44.7.0 运行 Gloom 原生扩展宿主，复用本机的固定版运行依赖。签名、图标、窗口可用信号、健康检查及 62 个服务入口检查通过。运行目录中的 `native.py`、`native_usage.py`、`native_attachments.py`、`native_services.py` 和 `runs.py` 已与源码逐字节比对。网站适配代码已同步到本机 DeekSuck 并重载网关。本次没有发布 GitHub 版本。

## 七个内核的真实运行

使用本机已加载的 oMLX 模型 `Qwen4-35B-A3B-SC117-UD-Q4_K_XL`，各内核在独立临时项目中执行。每次首帧后断开请求，再连接原运行。排队测试要求两轮都保存且能找回随机值。代码测试逐个核对文件语法树。附件测试上传两块带校验和的数据，工具需读出独立只读副本中的随机数，并从对应历史消息查询大小。该项验证文件工具读取，未验证七个内核的视觉理解。

| 内核 | 读取随机值并保存两轮 | 首轮读取工具 | 修复 twice 函数 | 读取分块附件 |
| --- | --- | --- | --- | --- |
| pi | 通过 | read | 通过 | 通过 |
| dsh | 通过 | read | 通过 | 通过 |
| codex | 通过 | Bash | 通过 | 通过 |
| claude | 通过 | Read, ToolSearch | 通过 | 通过 |
| opencode | 通过 | read | 通过 | 通过 |
| loop | 通过 | read | 通过 | 通过 |
| zcode | 通过 | Read, native_tool | 通过 | 通过 |

Pi 的第一次写入和 OpenCode 的首次附件读取被验收脚本拒绝。把一次性允许范围限定至测试目录里的目标文件后均完成。ZCode 第一次回读附件状态交给了错误的存储，现按引用来源分流并复验通过。六个非 ZCode 内核实测了 Gloom 的上下文查询、变更通知和模型请求指标，ZCode 保留原生通路。输入输出总量取模型报告，系统提示、工具定义和消息分布按请求结构估算。

## 专项结果及边界

- **前端**。真实 HTTP、SQLite、PTY 浏览器验收 13 项通过，包括项目管理、终端键盘、工具折叠、用量弹窗、轨迹、统计和分支。历史页面使用隔离样本。附件前端测试 10 项通过。Web 类型检查和变更范围架构检查通过。
- **插件**。原生窗口、扩展宿主进程的配对、重载及退出通过。插件目录出现过一次 `Plugin seed sources changed`，重跑整组及单项均通过，原因未定位。没有逐个安装和操作第三方插件。
- **长任务**。断开窗口后服务继续执行，队列保留顺序、会话和所有者。服务重启后待发队列暂停，等待原账号恢复，已派发且结果不确定的操作不会自动重复执行。未做数小时连续负载或七个内核任意原生进程崩溃后的无损续跑验收。
- **账号与套餐**。本机正式站管理员通过桌面登录，概览、充值与套餐查询、模型列表、本机在线状态及退出通过。没有进行付费请求。公网自动登录请求返回 HTTP 403，未验证 iPhone Safari 在公网的完整操作。
- **Pocket**。专用管理员入口直连本机。普通账号使用隔离 New API、网关和真实 Chisel 隧道，登录、设备在线、读取工作区、创建与移除临时项目、切换本地模型后撤销连接通过。测试直接调用绑定逻辑，未走正式站付费模型选择流程。网站侧 13 项测试通过。
- **9B**。本机 `qwen3.5-9b-abliterated-4bit` 完成标题生成和摘要，摘要保留了测试文件名。未做大窗口压测。
- **回归**。服务、队列、账号、运行事件和内核控制等 80 项通过。上下文改动后相关 47 项复测通过。两组有重合，包含模拟端点，未计作真实推理。部分 Python 测试退出时出现资源关闭警告。
- **可复用验收**。见 `tests/native-live-resume.py` 和 `tests/live-pocket.py`。验收会话和账号使用临时目录，未读取或删除用户的历史对话。

## 按已安装服务核对差异

以 `docs/service-interface-coverage.json` 为对照，通过 `natsum-service-slots.ts` 映射服务名，逐内核读取已安装应用的 `runtime.describe`。以下是同名接口的差集。原生桌面 IPC、前端实现、DeekSuck 的替代服务和缺少实现的接口需分别判断。不能用名字数量换算功能完成率。

### 六个非 ZCode 内核另外缺少的同名入口

Pi、DSH、Codex、Claude Code、OpenCode 和 Loop 各有相同的 22 项。未臆造工作流产物、回滚补丁或内部事件。

- **工作流模式、节点与产物** `syncDynamicWorkflowUserMode`、`conversationWorkflowRunEventsV4`、`conversationWorkflowRunArtifactsV4`、`conversationWorkflowRunArtifactDataV4`、`conversationWorkflowRunArtifactReadV4`、`conversationWorkflowRunWorkspaceV4`、`conversationWorkflowRunNodeResultV4`

- **文件变更、回退预览和后台命令** `backgroundBashOutputV4`、`conversationFileChangesV4`、`conversationFileRewindPreviewV4`

- **输入预测和插件提及** `conversationInputPredictionV4`、`getPluginMentionItems`

- **低峰调度和电脑操作状态** `onDynamicOffPeakLifecycle`、`controlOffPeakExecutionV4`、`hasActiveCuaOperationTurn`

- **会话调试、偏好、连接、事件和释放** `readSessionDebug`、`respondSessionRuntimePreferences`、`onDynamicProviderRuntimeHeadersRequest`、`onDynamicSessionRuntimePreferencesRequest`、`onDynamicRemoteConversationTelemetry`、`setConnectionFlowStateV4`、`disposeAll`

### 七个内核共同的 109 项同名 HTTP 差异

其中 50 项归属桌面扩展及插件服务，入口见 `backend/natsum-electron/renderer-service-ports.mjs`。另 3 项涉及前端登录与模型选择。余下 56 项为原版统计、订阅、低峰和加速卡业务，DeekSuck 只提供部分对应功能。没有将外部支付、加速卡等视作已完成。

- **oauthService** 共 1 项
  - `onDidChangeSession`

- **modelSelectionService** 共 2 项
  - `onDidChange`、`getView`

- **extensionsService** 共 7 项
  - `onDynamicContributions`、`onDynamicHostStatus`、`executeCommand`、`provideMentionItems`、`reload`
  - `getLogs`、`onDynamicLogs`

- **extensionViewsService** 共 10 项
  - `prepareView`、`viewRequest`、`closeView`、`onDynamicViewNotifications`、`onDynamicViewOpenRequests`
  - `ackViewOpen`、`onDynamicDraftRequests`、`ackDraftRequest`、`onDynamicNotificationRequests`、`ackNotificationRequest`

- **extensionGrantsService** 共 9 项
  - `onDynamicGrants`、`grant`、`revoke`、`describeEnable`、`getRecentActions`
  - `decideActivation`、`setNotificationsEnabled`、`onDynamicGrantRequests`、`ackGrantRequest`

- **usageStatsService** 共 10 项
  - `getCodingPlanCredits`、`getAppUsageSnapshot`、`getCodingPlanUsageSnapshot`、`getCodingPlanRegularTps`、`getCodingPlanResetStatus`
  - `requestCodingPlanResetOpportunity`、`useCodingPlanReset`、`markCodingPlanResetHistoryRead`、`getSnapshot`、`getEntitlementSnapshot`

- **codingPlanSubscriptionService** 共 33 项
  - `batchPreview`、`getStaticProducts`、`getStaticTeamProducts`、`getStartPlanPreview`、`getManualClaimPlanPreviews`
  - `claimManualPlan`、`getOffPeakClientConfig`、`getDynamicWorkflowClientConfig`、`getModelContextBudgetStrategy`、`getBillingDiscount`
  - `getRequestVerificationConfig`、`getForceUpdateConfig`、`productInfo`、`preview`、`createSign`
  - `updateSign`、`checkPayment`、`checkPendingOrders`、`queryStripeCards`、`bindStripeCard`
  - `unbindStripeCard`、`payStripe`、`checkPaypalSupport`、`createPaypalSetupToken`、`subscribePaypal`
  - `getEnterprisePricing`、`getEnterpriseBalance`、`calculateEnterpriseOrder`、`createEnterpriseOrder`、`getEnterprisePendingOrders`
  - `cancelEnterpriseOrder`、`continueEnterpriseOrderPayment`、`checkEnterpriseOrderStatus`

- **offPeakTaskService** 共 10 项
  - `getCodingPlanSupport`、`getTakeNumberAvailability`、`createTask`、`cancelTask`、`pauseTask`
  - `continueTask`、`deleteTask`、`deleteHistory`、`updateTask`、`get`

- **highspeedCardService** 共 3 项
  - `prepareTurn`、`invalidateCard`、`healthy`

- **genUiService** 共 6 项
  - `readDocument`、`prepareSandbox`、`getState`、`setState`、`listState`
  - `onStateChanged`

- **pluginUiBridgeService** 共 12 项
  - `validateInstance`、`recycleInstance`、`closeInstance`、`prepareSandbox`、`callTool`
  - `cancelToolCall`、`readResource`、`listResources`、`listResourceTemplates`、`subscribeResource`
  - `unsubscribeResource`、`listSurfaces`

- **pluginUiSamplingService** 共 2 项
  - `sample`、`cancelSampling`

- **pluginUiAppToolsService** 共 4 项
  - `registerAppTools`、`unregisterAppTools`、`claimAppToolCall`、`resolveAppToolCall`
