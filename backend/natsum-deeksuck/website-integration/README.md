# DeekSuck 网站对接源码

这些文件是当前网站运行的 Harness 对接模块的对应源码，随 Natsum 一起交付；网站的账号、Core 和 Gateway 继续归 DeekSuck 主项目维护。不要覆盖整个网站。

网站在原 `create_app` 中依次注册 `register_harness_routes`、`register_harness_client_routes`、`register_harness_feedback_routes`、`register_harness_share_routes`、`register_natsum_downloads`，以及既有 `register_device_routes` / Pocket 挂载。保留原 Gateway 的 `member`、CSRF、状态目录及真实 Core 用户校验。

`NATSUM_HARNESS_SOURCE_ROOT` 可以显式指定同版本 Natsum 源码目录；默认复用相邻 Natsum 源码。原客户端/分享 schema 和公开页通过 `backend/natsum-core/build-client-content.mjs`、`build-share.mjs`、`build-share-page.mjs` 从同版本源码生成。不包含任何网站账号、Cookie、会话数据库或发布状态。
