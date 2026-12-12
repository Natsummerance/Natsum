# Natsum 0.2.7 本机接入记录

2026-12-12，macOS arm64，构建 19。桌面端使用 Swift 和 WKWebView。安装包签名检查通过，重启后桌面窗口检测到了侧栏和输入框。运行目录中的控制器、网页入口、工作区服务和本次打包输入一致。

## 实际验证范围

| 检查 | 结果 |
| --- | --- |
| 项目、终端、历史和分支 | 浏览器 13 项通过。真实 HTTP、SQLite 和 PTY，使用临时目录，故意延迟终端按键验证输入顺序。移除项目保留了文件和历史。 |
| 七种内核历史 | 分别载入 7 份隔离样本，展开工具组，打开每轮用量和输入框下 4 个弹窗，切换轨迹、统计和对话，再从 Pi 回复创建独立分支。 |
| 内核进程 | 7 项控制与首轮请求通过，8 项搜索和正文读取通过，含 Pi 只读。运行真实内核进程，最终回归用本地模拟模型和网页内容。早期调试中 Pi 的 HTTP 实现覆盖了拦截器，曾向公网发出合成查询，DSH 也曾尝试访问测试网址。没有发送用户会话。 |
| 服务、事件、用量、会话和 MCP | 31 项通过，另测工作进程结束后的下一次请求自动恢复。部分测试退出时 Python 报告了未关闭的子进程或管道。 |
| 服务传输 | 10 项通道测试通过。按 Gloom 的事件命名规则区分 689 个方法、65 个事件，覆盖 62 个服务入口。这里用模拟服务核对请求及失败传递。 |
| 内置工具和模型路由 | 安装包内的浏览器及电脑控制服务各列出 25 和 9 个工具。未执行屏幕操作。cc-switch 的 3 项隔离配置测试通过。 |
| 前端构建 | Web TypeScript 和变更范围架构检查通过。全仓检查仍受缺少 Gloom 子包、脚本及桌面端类型错误影响。 |

## 尚未完成的部分

DeekSuck 登录、套餐扣费、跨设备 Pocket、生产 oMLX 和 9B 摘要没有使用真实账号或模型复验。上下文总量优先使用模型上报值，分类按请求中的内容比例估算。七个内核的全部长任务、中断恢复、审批、插件沙箱及各自专属能力还没有完成端到端验收。只替换了本机应用。

## 原接口与当前宿主声明的差异

以源码中的 `docs/service-interface-coverage.json` 为参照，向已安装的应用按内核读取 `runtime.describe`，按 `natsum-service-slots.ts` 映射服务名。下表只列未在相同宿主接口下声明的名字。前端直接实现、转到 DeekSuck、换用其他调用路径、内核不支持和真正缺失的接口都会出现在这里。已声明的接口也可能缺少业务实现，不能据此计算功能完成率。

### 七个内核共同的差异

- **oauthService** 共 1 项
  - `onDidChangeSession`
- **modelSelectionService** 共 2 项
  - `onDidChange`、`getView`
- **extensionsService** 共 7 项
  - `onDynamicContributions`、`onDynamicHostStatus`、`executeCommand`、`provideMentionItems`、`reload`、`getLogs`
  - `onDynamicLogs`
- **extensionViewsService** 共 10 项
  - `prepareView`、`viewRequest`、`closeView`、`onDynamicViewNotifications`、`onDynamicViewOpenRequests`、`ackViewOpen`
  - `onDynamicDraftRequests`、`ackDraftRequest`、`onDynamicNotificationRequests`、`ackNotificationRequest`
- **extensionGrantsService** 共 9 项
  - `onDynamicGrants`、`grant`、`revoke`、`describeEnable`、`getRecentActions`、`decideActivation`
  - `setNotificationsEnabled`、`onDynamicGrantRequests`、`ackGrantRequest`
- **usageStatsService** 共 10 项
  - `getCodingPlanCredits`、`getAppUsageSnapshot`、`getCodingPlanUsageSnapshot`、`getCodingPlanRegularTps`、`getCodingPlanResetStatus`、`requestCodingPlanResetOpportunity`
  - `useCodingPlanReset`、`markCodingPlanResetHistoryRead`、`getSnapshot`、`getEntitlementSnapshot`
- **codingPlanSubscriptionService** 共 33 项
  - `batchPreview`、`getStaticProducts`、`getStaticTeamProducts`、`getStartPlanPreview`、`getManualClaimPlanPreviews`、`claimManualPlan`
  - `getOffPeakClientConfig`、`getDynamicWorkflowClientConfig`、`getModelContextBudgetStrategy`、`getBillingDiscount`、`getRequestVerificationConfig`、`getForceUpdateConfig`
  - `productInfo`、`preview`、`createSign`、`updateSign`、`checkPayment`、`checkPendingOrders`
  - `queryStripeCards`、`bindStripeCard`、`unbindStripeCard`、`payStripe`、`checkPaypalSupport`、`createPaypalSetupToken`
  - `subscribePaypal`、`getEnterprisePricing`、`getEnterpriseBalance`、`calculateEnterpriseOrder`、`createEnterpriseOrder`、`getEnterprisePendingOrders`
  - `cancelEnterpriseOrder`、`continueEnterpriseOrderPayment`、`checkEnterpriseOrderStatus`
- **offPeakTaskService** 共 10 项
  - `getCodingPlanSupport`、`getTakeNumberAvailability`、`createTask`、`cancelTask`、`pauseTask`、`continueTask`
  - `deleteTask`、`deleteHistory`、`updateTask`、`get`
- **highspeedCardService** 共 3 项
  - `prepareTurn`、`invalidateCard`、`healthy`
- **genUiService** 共 6 项
  - `readDocument`、`prepareSandbox`、`getState`、`setState`、`listState`、`onStateChanged`
- **pluginUiBridgeService** 共 12 项
  - `validateInstance`、`recycleInstance`、`closeInstance`、`prepareSandbox`、`callTool`、`cancelToolCall`
  - `readResource`、`listResources`、`listResourceTemplates`、`subscribeResource`、`unsubscribeResource`、`listSurfaces`
- **pluginUiSamplingService** 共 2 项
  - `sample`、`cancelSampling`
- **pluginUiAppToolsService** 共 4 项
  - `registerAppTools`、`unregisterAppTools`、`claimAppToolCall`、`resolveAppToolCall`
- **hooksService** 共 1 项
  - `grantWorkspaceHookTrust`

### DSH、Pi、Codex、Claude Code、OpenCode 和 Loop 另有的差异

- **gloomAgentService** 共 93 项
  - `prepareStorage`、`getStorageStartupState`、`onDynamicStorageStartupState`、`syncDynamicWorkflowUserMode`、`supportsExtensionInputSource`、`readSessionDebug`
  - `grantWorkspaceHookTrust`、`listPlugins`、`getSkillReferenceCatalog`、`openMcpUiInstance`、`validateMcpUiInstance`、`recycleMcpUiInstance`
  - `closeMcpUiInstance`、`readMcpResource`、`sampleMcpApp`、`cancelMcpAppSampling`、`callMcpToolForUi`、`cancelMcpToolCallForUi`
  - `readMcpResourceForUi`、`listMcpResourcesForUi`、`listMcpResourceTemplatesForUi`、`subscribeMcpResourceForUi`、`unsubscribeMcpResourceForUi`、`registerAppToolsForUi`
  - `unregisterAppToolsForUi`、`claimAppToolCallForUi`、`resolveAppToolCallForUi`、`listPluginUiSurfaces`、`listSavedWorkflows`、`getSavedWorkflow`
  - `updateSavedWorkflowMeta`、`deleteSavedWorkflow`、`listSavedWorkflowRuns`、`moveSavedWorkflow`、`saveSavedWorkflowFromRun`、`findSavedWorkflowForRun`
  - `resolveSuggestedPluginReference`、`onDynamicPluginOperationProgress`、`getPluginsOverview`、`collectLocalRuntimeChildProcesses`、`addPluginMarketplace`、`removePluginMarketplace`
  - `updatePluginMarketplace`、`installPlugin`、`cancelPluginOperation`、`uninstallPlugin`、`updatePlugin`、`restoreBuiltinPlugin`
  - `configurePlugin`、`resetPluginConfig`、`validatePlugin`、`describePlugin`、`setPluginEnabled`、`setWorkspacePluginTrust`
  - `goalSession`、`respondSessionRuntimePreferences`、`onDynamicProviderRuntimeHeadersRequest`、`onDynamicWorkspaceProviderRuntimeHeadersRequest`、`onDynamicWorkspaceProviderRuntimeHeadersCancelled`、`onDynamicSessionRuntimePreferencesRequest`
  - `onDynamicProcessResourceSample`、`onDynamicRemoteConversationTelemetry`、`onDynamicMcpTelemetry`、`onDynamicMcpResourceSamples`、`onDynamicToolExecResource`、`setConnectionFlowStateV4`
  - `conversationInputPredictionV4`、`conversationWorkflowRunEventsV4`、`conversationWorkflowRunArtifactsV4`、`conversationWorkflowRunArtifactDataV4`、`conversationWorkflowRunArtifactReadV4`、`conversationWorkflowRunWorkspaceV4`
  - `conversationWorkflowRunNodeResultV4`、`backgroundBashOutputV4`、`conversationFileChangesV4`、`conversationFileRewindPreviewV4`、`attachmentBeginV4`、`attachmentChunkV4`
  - `attachmentCommitV4`、`attachmentAbortV4`、`attachmentPreviewSourceV4`、`attachmentReadV4`、`conversationAttachmentReadV4`、`conversationAttachmentStatV4`
  - `getContextComposition`、`getPluginMentionItems`、`onDynamicContextCompositionChanged`、`onDynamicModelRequestMetrics`、`onDynamicOffPeakLifecycle`、`controlOffPeakExecutionV4`
  - `onDynamicPluginUiToolResult`、`hasActiveCuaOperationTurn`、`disposeAll`
