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
