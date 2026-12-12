# Natsum 原服务装配

原本地服务使用源码工厂、原 RPC 方法与真实事件，不以空代理视作接通。目录同步、设备状态、引导记录、媒体预览、附件暂存和广播复用原实现；配置与数据库限定于 Natsum 资料目录。目录扫描与导入只能由对应用户操作触发。

每个服务桥实例生成稳定的 `attachmentId`，在所有 `/gloom` 方法和事件 subscribe/poll/unsubscribe 的顶层传递，供原连接 scope 区分 Desktop/Pocket 的订阅归属。它只是传输身份元数据，不授予权限；账号、客户端模式及连接信任仍由服务端验证。

内核专属控制按当前真实 capabilities 与 DSH 预设子能力显隐。分享管理和受管 worktree 清单是已装配 Host owner 的能力，设置入口按实际 RPC 方法目录显示，不再固定隐藏或要求一个并未声明的整组 `worktrees` 内核能力。清单管理入口不代表原生 worktree 分叉已适配；创建/分叉仍由原服务与当前内核逐项校验。

原 Gloom 插件目录的 Skills/Commands 初始化按 `nativePluginManagement` 的真实适配能力启用，不能保持全局 `false`，也不能借其它内核有不同插件体系就冒充同一 Gloom 插件合同已接通。

浏览器控制设置同时要求内核 `browserControl` 与真实载体的 `browserViewAttachGuest` / `onBrowserViewReady` 端口。Electron 的能力不能仅凭同一内核声明扩展到 WK/Pocket；后台 guest 的驻留仍由原生命周期管理，不随当前内核或草稿切换卸载。

DeekSuck 套餐权益来自同账号 `/api/recharge` 的实际 tier 和订单；余额来自 `/api/overview`。未登录返回未登录，网络失败报告真实失败。不能固定返回 `no_plan`，不能把余额积分当成剩余请求次数，也不能捏造月度重置、有效期或 Gloom 付费订阅。

隔离集成场景：原工厂经真实 JSONL 调用进行设备记录持久化、广播与领取锁、实际文件媒体预览、零复制附件、同步目录合同与写入权限检查，不访问私人会话或运行模型。

自定义指令由同一原 `createSettingServiceWithMigrations` 的文件方法原子写入 Natsum 资料目录中的 `features/.gloom/AGENTS.md`，不再用设置字符串和虚构文件路径代替。首次读取时，仅当真实文件不存在，才迁移已有 `userInstructions`；用户明确保存的空文件不能被旧值覆盖。读取与保存沿用原队列、文件锁、100KB 限制和 0600 权限。内核必须读取同一事实源。公开 Setting 更新保留原账号 CAS；JSON 删除可选字段使用经过原 schema 校验的 `clearFields` 边带。数据目录迁移必须经整个 Natsum 状态根的停写与迁移所有者，不能只复制 Gloom 子目录后宣布完成。

媒体预览使用原 `createRemoteMediaPreviewProxy` 的完整 `prepare`、`refreshPlaybackUrl`、`release`，保留原 Range、并发、期限、令牌轮换与背压。Natsum 仅把返回地址映射到同源流式路径，并按真实工作区、账号和活动租约解析，不将私有媒体作为公开发布内容。手机断线不销毁任务；释放或刷新租约后旧媒体地址失效。隔离场景覆盖实际 WAV 的 206 字节读取、账号隔离、令牌刷新及释放。

```mermaid
sequenceDiagram
    participant UI as Desktop / Pocket
    participant HTTP as Natsum HTTP
    participant Owner as 同一原服务所有者
    participant Site as DeekSuck 网站
    UI->>HTTP: 原方法、真实账号、工作区
    HTTP->>Owner: 完整参数 / CAS / 客户端模式
    Owner->>Site: 本站配置、反馈、发布内容
    Site-->>Owner: 原状态、响应、真实文件
    Owner-->>UI: 事件 / 活动租约 / 实际指令文件
    UI->>HTTP: 媒体 Range / 附件下载
    HTTP->>Owner: 验证账号与活动租约
    Owner-->>HTTP: 原流、Content-Range、CSP
    HTTP-->>UI: 保留状态与字节，按背压传输
```


## 原生分叉账本与发布约束

工作树分叉复用原 ManagedWorktree、V4 fork 与真实原生账本。主历史响应以 `nativeLedger.kind=worktreeFork` 携带官方原行，真实导入才保留 `nativeImport`；不用虚构输入或扁平父会话生成新历史。已确认落入原账本的 Host request ID 才可加入 coveredRequestIds 去重，观察时间/Revision不充当原子水位。删除复用原 V4 preview/revision/execute，只按原确认的 sessionIds 清 Host 元数据；共享profile和其他分支不得整目录清除。

源码构建同时保留 Web/Pocket 与原 Electron renderer。新 Mac 平台发布独立选择各平台最近已校验产物，不因 Windows/Linux 未同步而隐藏新 Mac 包，也不把旧平台文件冒充新版本。

原公开 CUA 包确认为 unavailable placeholder 时不启用虚假 PiP 能力；不拷贝用户安装的专有 Helper作为可分发源码。

## 目录、服务事件与用量联动

工作区和原服务目录就绪后允许打开设置。模型目录独立加载，空目录、请求失败和刷新中分别呈现，刷新失败保留上次成功的目录。内核选择与本轮实际执行器分开显示，事件订阅随所属服务切换，并保持注册确认、取消和释放顺序。写入成功后的刷新失败不得重复提交写操作。按原接口契约核对服务、方法和事件，未实现的操作不得以成功或静默空订阅应答。

个人套餐与用量按 DeekSuck 服务给出的积分、模型和时间范围呈现。网站不提供的重置权益不展示为可用。沿用 Gloom 的工作区及设置布局、ZCode 的用量字段、DSH 的计数口径和 Dumps 可收缩的输入控件，桌面和 Pocket 共用界面状态。

## 0.2.8 原生宿主与真实内核验收

- 桌面使用已锁定的原生 Electron Main、preload 和 Window Host。扩展、视图、授权、GenUI、插件沙箱、采样和应用工具由原服务实例提供。Web 和 Pocket 沿用原有平台判定。
- 工作区级插件、信任、工作流及 MCP 面板由同一工作区的 Gloom 宿主管理。所有用户会话操作保留真实执行器、账户及工作区，不能将其他内核的对话切换到 ZCode 执行。仓库的原厂套餐与 DeekSuck 网站的实际权益分离。
- 服务端持有运行和队列，窗口离开后任务继续。恢复沿用原 requestId 和序号，用户授权只应用到对应工具调用。用在运行的本地模型和七个真实内核验证文件操作与恢复。登录和设备状态以 DeekSuck 站点实际响应为准。
- 验收顺序为独立工作区启动 → 选定已驻留模型和执行器 → 提交任务 → 断开页面 → 回到同一任务 → 确认状态、工具执行与落盘。桌面宿主另验原生扩展进程、沙箱窗口和授权。


## 0.2.9 服务对接
- Pocket 的文档、模块预加载、样式及懒加载资源以当前挂载目录为基准。手机首次登录后仅进入账号自有设备，站点管理员仍有本机入口。
- 工作流、调试、文件变更与后台输出均读取对应会话的真实工作记录。通用插件、运行配置和桌面生命周期由 Gloom 宿主处理。内核没有对应操作时不制造产物或成功回执。
- 验收覆盖实际网页加载、队列断开重连、跨会话隔离、原生协议形状和安装包检查。

## 0.2.10 本机闲时任务和内核能力

- 在原生任务中心创建、修改、暂停、继续和取消闲时任务。工作区、账号和所选内核随任务保存，不能把其他账号的任务带到本机账号下。只在普通运行及队列空闲时提交，沿用会话权限与原生历史。重启后待派发项需确认继续，已派发项从真实记录恢复状态，不能重复发送。
- 账户只展示网站实际提供的套餐、积分和微信订单状态。套餐预览不产生订单，付款和回执必须由用户主动操作。缺少原站支付方式时不展示对应控件。
- 会话内根据实际内核启用计划、工作流和团队。用原生控件操作、切换内核并检查事件与产物。桌面插件需要实际经过扩展宿主调用，不能将远程浏览器当作本机插件宿主。

```mermaid
sequenceDiagram
  participant UI as Gloom
  participant S as 闲时任务管理器
  participant R as 本机运行服务
  participant K as 选定内核
  UI->>S: 创建或修改
  S->>S: 保存账号、会话和模型
  S->>R: 空闲后按原权限派发一次
  R->>K: 原生运行
  K-->>R: 工具与完成事件
  R-->>S: 持久化的实际结果
  S-->>UI: 列表和会话链接
```

## 工作流与商业入口修订

对话框的工作流操作只导航至 Gloom 自动化页的工作流标签。使用原生 SavedWorkflowsSection、SavedWorkflowCard、SavedWorkflowLaunchDialog、详情及会话状态区。导入只添加文件选择入口，保存至当前项目的 ZCode 原生目录，转换元数据标识，拒绝覆盖同名定义。原先的独立编辑器、示例代码和浏览器库不再作为新定义或运行的所有者。由服务端驱动工作流，每个角色使用选定内核，运行与产物归属发起项目和会话。受限读取及命令单独确认，变更后的脚本重新检查。验收覆盖导入、原生启动、双角色、历史与文件。

仅展示网站支持的消费与充值功能。移除原站支付渠道、促销、企业购买、抽卡及额度重置入口。账号、模型和桌面扩展按实际宿主核对接口，不往 HTTP 目录登记无实现的别名。

```mermaid
sequenceDiagram
    participant H as Gloom 工作流
    participant Z as ZCode 目录
    participant W as 工作流服务
    participant R as 本机运行服务
    H->>Z: 导入和查询
    H->>W: 指定项目、名称及参数
    W->>Z: 读取定义
    W-->>H: 检查结果及读取范围
    H->>W: 确认本次授权
    W->>R: 由所选内核逐步执行
    R-->>H: 原生消息、状态及产物
```

## 本机工作流停止与重开

Gloom 的运行卡向当前父会话发送原生 cancelBackgroundWork，workId 使用 runId。服务核对项目、父会话和运行标识，只打断该运行持有的当前角色并阻止后续角色启动。已结束的请求可以重放回执。ZCode 重开中枢会话时从本地运行记录确定归属，独立 CLI 发起的工作流仍由原协议处理。
