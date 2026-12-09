# Natsum 持久化核心

本模块仅保存会话、任务和事件；不连接服务、不启动执行器、不执行命令，也不证明上游恰好执行一次。使用 Node.js 24 内置 `node:sqlite`，无第三方运行依赖。由宿主显式给出独立数据库路径并负责访问控制、保密、备份及生命周期。

`createSession({requestId, workspace, executor})` 和 `createJob({sessionId, request})` 将全局 `requestId` 与规范化请求绑定：相同请求返回原始 ID；相同 ID 不同操作或内容抛出冲突。事件的稳定 `eventId` 由来源提供，完全相同的重试返回原事件，不同内容冲突。按会话递增的 `sequence` 与事件在 `BEGIN IMMEDIATE` 事务内分配并提交。

`requestCancel({jobId, requestId})` 只持久化 `cancelling`，不代表执行器已停止；`transitionJob` 到 `cancelled` 必须提供非空来源和外部确认引用。存储层不验证外部确认的真实性，调用者必须先实际核验。断线或崩溃后用 `uncertain` 表示未决；不得依据本地记录自动重发有副作用的任务。

`getSession`、`listSessions`、`getJob`、`listJobs` 和 `listEvents(sessionId, {after, limit})` 返回已提交数据；`appendEvent` 接收非状态事件，状态事件只能通过 `transitionJob` 或 `requestCancel` 与任务状态原子写入。所有附带内容仅支持 JSON 值；不得放入密钥或与任务无关的私人数据。会话/任务列表暂按创建时间和 ID 排序，使用 `limit`/`offset`；事件按持久序号做游标分页。

运行 `npm test`（无需安装依赖）。当前没有 RPC、鉴权、加密、自动备份、事件流订阅、保留策略、数据库迁移框架或上游适配器，进程外读取权限由宿主承担。`node:sqlite` API 以当前 Node 24 为准。

## 会话历史 JSONL 桥

`node src/history-jsonl.mjs <独立数据库路径>` 只从 stdin 逐行读取 JSON、向 stdout 逐行输出 JSON，错误写为响应中的 `{id,ok:false,error:{code,message}}`。不打开 HTTP，不连接执行器或模型。创建的新数据库权限为 `0600`；已有数据库权限不修改。

- `{id,op:"append",workspace,sessionId,expectedTurnCount,turn}`：追加一个已经结束的 `LocalTurn`；`expectedTurnCount` 必须等于已保存轮数。相同 turn ID 和内容的重试幂等返回；内容不一致返回 `IDEMPOTENCY_CONFLICT`，不同轮次并发争用返回 `REVISION_CONFLICT`。成功值为 `{id,turnCount,appended}`。
- `{id,op:"list",workspace,limit?,offset?}`：返回该 workspace 的 `{sessions:[{id,title,createdAt,updatedAt,turnCount}]}`。
- `{id,op:"load",workspace,sessionId}`：返回 `{id,turns:[...]}`，只能读取该 workspace 的数据。

保留客户端 session/turn ID 和所有实际提供的文本、思考、用量及结束状态；不得用它证明模型后台计算已取消。单条请求上限 32 MiB、单轮上限 24 MiB。workspace 必须由宿主先完成规范化和授权；本地路径字符串隔离不是用户身份认证，也不提供加密。
