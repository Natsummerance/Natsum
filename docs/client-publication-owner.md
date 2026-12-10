# 客户端内容发布 owner

Natsum 的 `clientConfig`、`clientScenes`、`marketingTouch`、`cloudContent` 使用原工厂。仅 API transport 改为当前 DeekSuck 的固定来源，复用原 schema、缓存、账号 scope、图片哈希、ZIP 解包和 sandbox lease。源码入口为 `backend/natsum-core/client-content-entry.ts`，构建为 `build-client-content.mjs`，装配为 `src/client-content.mjs`。

`createNatsumClientContentServices({profile,appVersion,resolveOrigin,request})` 要求真实应用版本和当前服务来源；不自行假定网站域名。其 `request('clientContent', …)` 传递固定发布路径、原查询参数、原语言/设备/版本头及 action body。账号 Cookie 仍由现有 Natsum 账号桥持有，不作 Bearer/JWT、不写入发布配置。账号切换不会共用原配置快照或营销 scope。

网站源码 `projects/deeksuck/backend/harness_client_publication.py` 由网站 main app 挂载。状态独立保存在 `gateway.state/harness-client`，不读取 `/api/content` 的私人作品。默认配置来自版本化的 `backend/defaults/natsum-client-publication-v1.json`；它明确不发布模型迁移、插件推荐、Gloom booster 权益或营销。场景与投放在管理员发布前返回真实 404。

管理员沿现有网站登录和 CSRF 边界使用：

| 方法 | 路径 | 内容 |
|---|---|---|
| GET | `/api/admin/harness/client/publications` | 读取各类真实发布值、版本及撤销状态 |
| PUT | `/api/admin/harness/client/publications/{configs,scenes,marketing}` | JSON `{value: 原 wire envelope, expectedRevision?: 整数}` |
| DELETE | 同上，可带 `?expectedRevision=` | 撤销并递增版本；重启不会恢复已撤销配置 |
| POST | `/api/admin/harness/client/assets?name=文件名` | 原始 PNG/JPEG/WebP/MP4/ZIP bytes，返回本站 `src/sha256/sizeBytes/mime` |

配置和投放用原客户端 schema 校验；场景按原 interface 结构校验。校验器通过现有 Node 的独立 stdin/stdout CLI 执行，不启动服务、不联网。只保存已验证的公开字段，未知私密字段不会跟随原 envelope 被公开。源只允许本站链接；不恢复 Gloom/CDN，不能发布并不存在的 Gloom 套餐领取操作。

资产按 SHA-256 不可变存储。只有被当前发布引用的资产可从 `/api/harness/client/assets/{sha256}` 公开读取，撤销后立即 404，响应不作长效缓存。普通资产上限 16MiB，ZIP 沿原 8MiB、解包及 sandbox 约束。投放 action 仅记录当前网站账号对已发布活动的确认/取消，不领取套餐、改变余额或捏造预算。

定向验证使用隔离临时状态和合成内容：网站 `backend.tests.test_harness_client_publication`；Natsum `tests/client-content.mjs`。不使用真实营销、用户作品或模型。
