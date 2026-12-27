# Natsum 桌面设备同步

桌面用户在 Gloom 原「数据同步」里选择已连接的设备、分类与具体项目。技能、MCP、内联插件和用户配置沿用原版推送流程。命令由用户配置的 commands 分类承载。市场插件仍使用已有插件管理和来源镜像接口。拒绝自行下载、推送未选内容或绕过覆盖确认。

```text
本机设置 → 原生桌面 MessagePort → 已验证的 Natsum 本机服务
      └─ 已选设备的 source-settings 附件 → 已认证的 /ws/host → 目标原生服务
```

服务端只向桌面授权连接提供设备同步通道。普通 WebSocket、Pocket 和公开 HTTP 接口不能写入同步载荷。原有项目校验、版本哈希、大小上限、插件启用策略及冲突选择由各自原生实现持有，Web 与手机保持原平台能力。旧站的内置云端不会加入同步路径。

桌面的设备列表和 source-settings 附件共用原 Window Host 的连接实例，沿用已保存的设置与设备凭据。上次推送结果继续保存在 Natsum 的 `profile/device-sync-state.json`，不新增第二份状态。手机附加端口也必须拒绝配置导入，同时保留原移动端 MCP 管理和引导状态读取。验收在隔离目录中覆盖既有设备历史、桌面导入、覆盖保护、手机拒绝和本地插件市场镜像。

验收使用两份隔离配置、真实桌面请求传输和原生 Source Server。逐项导出、导入、重读、比对并验证重复创建与过期覆盖，核查普通 Web 及 Pocket 不能导入。服务端从 `packages/server/src/http.ts` 更新后，在仓库根运行 `node backend/natsum-core/build-source-server.mjs` 重新生成受版本控制的同源构件。

仅在具备原生设备附件端口和同步服务的桌面端显示「远程设备」「数据同步」。保留原连接弹窗、推送规则、迁移向导，禁止 Natsum 启动时自动弹出迁移或扫描历史。隐藏窗口的验收入口在原 NativeServer 测试中另设 `NATSUM_ELECTRON_SYNC_ENTRY_PROBE=1`，实际点击原设置导航、设备页、规则和迁移。验收只记录布尔结果。
