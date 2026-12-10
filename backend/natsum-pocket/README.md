# Natsum Pocket

复用 MIT 的 DSH Pocket 0.0.7 网关源码，使用同一 Natsum 响应式 Gloom 界面。此处是 DSH 网关适配，不声称实现了 Gloom `/remote/v4` relay。

```sh
node backend/natsum-pocket/build.mjs
node backend/natsum-pocket/dist/main.mjs
```

默认只监听 `127.0.0.1:7320`，自动探测已有的 `5197`、`5279` 工作区；不会启动或重启模型、桌面应用。可设置 `NATSUM_POCKET_UPSTREAM`（回环 HTTP origin）、`NATSUM_POCKET_PORT`、`NATSUM_POCKET_BIND`、`NATSUM_POCKET_HOME`。独立局域网 Pocket 网关使用下述设备配对。网站 `/natsum/` 使用同账号设备授权：管理员直连本机源码服务（桌面部署实例为 `5279`），会员通过已绑定电脑的 Chisel 通道连接原 Natsum 服务，无须额外配对。

配对码在 `NATSUM_POCKET_HOME/pocket/status.json`（默认 `~/.natsum/pocket/status.json`，0600），每十分钟和成功配对后更新。设备记录与签名密钥位于同一个私有目录。`/pocket/*` 管理接口不向手机公开。设备 Cookie 沿用 `dsh-pocket-session`，值由本适配的独立密钥签名，与原 DSH Pocket 不通用。

`src/host`、`src/shared` 是保留的可编辑上游源码，来源和原始 SHA256 见 `upstream.json`。`dist` 和 PNG 图标从源码及 Natsum SVG 生成。`vendor/http-proxy` 复用本机已安装的 MIT 第三方依赖，来源与哈希已记录；没有新增依赖下载。其许可证见同目录 `LICENSE`，网关许可见本目录 `LICENSE`。
