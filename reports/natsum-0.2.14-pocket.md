# Natsum 0.2.14 Pocket 隔离验收

在临时目录内创建 DeekSuck 测试账号和 SQLite，运行网站原有 ASGI 挂载及 Natsum 真实 HTTP 服务。只把测试设备的反向端口直接接到临时回环地址。账号 Core 响应和传输撤权时的分段字节使用受控样本，未建立公网隧道、读生产数据、调用模型、重启网站或发布。

- 七个内核都完成 `helloConversationV4` 和 `mobileRemote` 初始化，手机协商为 `web-remote-replayable`。管理员直连与普通设备归属独立。跨账号访问、失效绑定和手机伪造本机权限被拒绝。
- 同账号双窗口的会话、索引及配置订阅按连接释放，事件可按游标重放。手机关闭工作区保留原生进程。Loop 桌面可见的 `/trust` 在手机隐藏，直接通过 V4 提交也被内核拒绝。
- 实测计划开关、目标暂停及恢复、旧修订拒绝、真实阻塞的审批与计划问答、暂缓自动处理及结果回传。问答由临时任务触发。
- 实测分块附件重复投递、提交校验、跨会话拒绝、40,000 字节正文带附件入队、41,000 字节编辑和编辑锁幂等。关闭自动派发，未执行模型请求。
- DSH 原生网关验证固定长度与分块上传、二进制响应及 `remoteAccess/follow` 事件回放。网站对 NDJSON 和原生传输定期复核授权，退出后停止后续传输，保留原始字节。
- Gloom DWF 经 Pocket 导入和检查，拒绝未授权读取，确认后运行 96 步文件读取脚本，调整并发、停止、断点恢复、发布 Markdown。V4 通过项目及会话匹配的运行日志展示没有模型轮次的图和产物。

网站 `backend/dsh_pocket.py` 与随附源码镜像同步 Natsum 改动，保留网站原有的 DSH 静态资源压缩差异。镜像清单 13 项校验一致。2026-12-26 已在站点空闲时通过站点管理器重新加载网关。原账号核心、模型适配器和 Cloudflare 隧道保持在线。公网 [Pocket](https://ai.iphone5.cn/natsum/) 在未登录状态下返回带登录表单的 HTTP 401 页面。此次未用正式账号在实体 iPhone 上重新登录。

隔离站点的二次实测使用真实账号核心、反向连接及 390 × 844 手机视口，分别验证管理员与普通账号授权、项目添加／改名／移除、Pi 经 oMLX 读取文件和会话用量回传。套餐查询和订单去重在临时数据库验证，余额不变。未对正式账号下单或扣费。

从 Natsum 根目录复验

```sh
PYTHONPATH=tests:backend/natsum-service ../../toolchains/envs/deeksuck/bin/python -B -m unittest test_pocket_remote_capabilities
node --experimental-strip-types --test backend/natsum-pocket/native-fetch.test.mjs
(cd ../deeksuck && ../../toolchains/envs/deeksuck/bin/python -B -m unittest backend.tests.test_natsum_devices backend.tests.test_dsh_pocket)
```
