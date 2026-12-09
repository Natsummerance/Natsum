# Natsum 本地免登录入口

日常入口由项目根的 `python3 scripts/run_local.py --workspace examples/workspace` 启动。浏览器使用 `http://127.0.0.1:5197/`，本机账号可选。执行器、设置和工作区数据通过同源的 Natsum 服务访问。具体范围见 [验收记录](../../../../reports/本机集成验收.md)。

## 单独调试断开连接的界面

在 `packages/web` 运行以下命令可以查看 Gloom 原工作台的断线状态。

```sh
../../node_modules/.bin/vite --config vite.natsum.config.ts
```

访问 `http://127.0.0.1:5188/`。它显示 Gloom 原工作台，并明确提示本地免登录、后端未连接；文件、任务、模型等请求返回不可用。内部的 `natsum://未连接` 仅用于满足 Gloom 当前 shell 对工作区 key 的要求，不指向本地目录、不代表已创建项目；本入口不恢复原服务的任务或项目。项目空任务状态在此入口隐藏，因为断线时结果未知。Dumps 面板使用原组件的受控宿主，断线时不构造目录数据。

此配置覆盖原 Web 的所有旧服务代理，拒绝本地 `/api/*`、`/ws` 和原 `index.html`；未配置文件服务时 CSP 的 `connect-src 'none'` 阻止浏览器发起连接，禁用原社区和登录入口。此 CSP 也阻止 Vite HMR WebSocket，因此代码变更后需手动刷新。只使用本文件中的专用启动命令，原 Gloom Web 配置和 `src/main.tsx` 仍包含其自身 OAuth、在线端点和 3030 代理，不能当作 Natsum 启动入口。

## 接入位置

`natsum-offline.tsx` 将本机服务、插件和工作区注入原版 Root。缺少的功能通过 `natsum-offline-services.ts` 返回明确的未连接状态。不要直接启动 Gloom 默认 Web 入口，它仍保留上游代理和账号配置。
