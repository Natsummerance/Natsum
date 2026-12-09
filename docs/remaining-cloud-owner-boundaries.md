# 剩余云业务 owner 边界

传输槽存在不等于业务已接入。当前四个客户端内容工厂已有独立 Deek 发布 owner；反馈已接原工厂与独立会员工单/分片文件 owner。下列原业务不能用现有网站的不同业务对象冒充。

| 原合同 | 实际依赖 | 现有 Deek 边界 |
|---|---|---|
| OAuth 17 | 原 OAuthService 的 state、授权码交换、refresh、polling flow、token 生命周期及受信网站交接 | 当前是 password + HttpOnly session。它不是 OAuthTokenSet；Cookie 不能写入 accessToken/Gloom JWT 字段，用户资料也不能伪装成已完成 OAuth。 |
| OffPeak 11 | CodingPlan 支持、真实 ticket availability/取号/status/settle，以及原本地任务编排、凭据和执行状态 | 现任务队列和会员 credits 不等于闲时套餐票号或核销能力。不能用普通 automation 记录伪造票据。 |
| HighspeedCard 5 | draw/healthy、卡生命周期、双账户身份、实际模型覆盖与卡使用量 | 普通优先级、并发或充值档位不等于加速卡。没有真实卡业务时不能创建卡 ID、用量或剩余额度。 |

原源码依据分别是 `packages/services/src/oauth/oauthService.ts`、`conversation-share/conversationShareHttpClient.ts`、`session/offPeakServerClient.ts`、`highspeed/highspeedCardService.ts`。这些原业务若要接 Deek，需要新的真实对应 owner 或公开声明的产品策略；当前不恢复 Gloom 云图，不拿返回空数组、假 token、固定成功或适配器暂缺充当完成。

ConversationShare 原13成员现已复用原工厂，接独立 `harness_share.py` 的发布副本、真实账号归属、附件哈希/格式核验、披露确认、preview/continuation grant、撤销/恢复/删除。它不读取私有 `/api/conversations` 或 `/api/content`。原ZCode账本、附件与sharedContext导入是当前真实适配；其他6核不能因此宣称支持同一导入合同。原公开页面与只读时间线已复用，网站同源资源与 pending 导入URL经Chrome合成专项；未调用模型或读取用户聊天。格式/哈希校验不是秘密扫描，保留原披露确认。
