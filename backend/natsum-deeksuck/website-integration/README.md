# DeekSuck 网站对接源码

这些文件是当前网站运行的 Harness 对接模块的对应源码，随 Natsum 一起交付；网站的账号、Core 和 Gateway 继续归 DeekSuck 主项目维护。不要覆盖整个网站。

网站在原 `create_app` 中依次注册 `register_harness_routes`、`register_harness_client_routes`、`register_harness_feedback_routes`、`register_harness_share_routes`、`register_natsum_downloads`，以及既有 `register_device_routes` / Pocket 挂载。保留原 Gateway 的 `member`、CSRF、状态目录及真实 Core 用户校验。

`NATSUM_HARNESS_SOURCE_ROOT` 可以显式指定同版本 Natsum 源码目录；默认复用相邻 Natsum 源码。原客户端/分享 schema 和公开页通过 `backend/natsum-core/build-client-content.mjs`、`build-share.mjs`、`build-share-page.mjs` 从同版本源码生成。不包含任何网站账号、Cookie、会话数据库或发布状态。

## 0.2.20 的设备通道

网站需同时部署 `backend/natsum_devices.py` 和 `backend/natsum_pocket_link.py`。新版客户端通过同一账号登记设备，使用随包 Node.js 连接本站的 `/api/harness/pocket/{device_id}`。身份材料只在加密通道内提交。网站反向代理需允许 WebSocket，客户端无需另装 Chisel。原有客户端可以继续使用旧通道。停用设备、注销或换绑会使旧连接和未完成的私有响应失效。

配置 `DEEKSUCK_NATSUM_WEB_DIST` 时请指向同一版 `natsum-web-dist`。网站只复用与当前设备页面精确匹配的内置静态资源。会话、任务及工作区文件均从该设备获取。
