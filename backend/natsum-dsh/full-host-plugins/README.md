# 原 Dumps 实验宿主

这里固定保存原 `0.2.3-alpha.4` 的 Sidechat、Claude Code Mods、Dumps Chat Import 宿主源码，不读取原应用会话、配置或凭据。来源、修订与逐文件 SHA-256 见 `SOURCE.json`，MIT 许可见 `LICENSE.upstream`。

`src/` 是完整可编辑宿主逻辑；`metadata/remote.js` 是原生成器产出的声明式 Typert Zod codec 表。没有采用上游预编译业务模块。修改 vendored 源码后须将 `SOURCE.json` 对应哈希更新并记录补丁原因。

运行 `node backend/natsum-dsh/full-host-plugins/build.mjs` 只编译源码，不运行插件或模型。产出三个同名 `.mjs`，导出原工厂 `Original`、原 `remoteContribution` 与薄 `apply` 装配；后者在同一 `ctx.typert` 登记原声明，再挂原工厂。`@dumps/*` 在构建时映射为已安装的 `@deepseek-ai/*`，运行时共用现有 Cordis、SessionController、Connection、权限和持久化。`BUILD.json` 记录产物哈希与依赖映射。

Sidechat 仍通过原 SessionController fork；Chat Import 仍使用原 `/api/dumps-chat-import/archive` Connection 流式上传路由；Mods 仍按原事件与原工具/命令守卫执行。工厂登记本身不宣称这些业务已通过完整界面验收。
