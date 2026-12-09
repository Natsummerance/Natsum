# 原 Electron owner 的最小复用切点

原 Main/Window Host 产品入口已接通并在隔离 NativeServer 上完成隐藏启动验证；当前安装的 Swift 应用不因此自动切换。原合同的业务完成情况继续以 service-interface-coverage 清单为准。

| 现成入口 | 保留原 owner | 必须适配的边界 |
|---|---|---|
| `frontend/gloom-app/packages/desktop/src/main/index.ts` | BrowserWindow、Main IPC、原窗口生命周期；`createExtensionHostSupervisor`、`installPluginSandboxHost` | 应用名/数据根/启动 URL 改为 Natsum；原 ARMS、云端 rollout、原云 updater 的启动副作用须在 bootstrap 入口隔离，不能直接启动整份云服务图。 |
| `packages/desktop/src/preload/index.ts` 与 `preload/pluginSandbox/*` | 原 contextBridge、宿主/guest 端口与 sender 归属检查 | 继续由真实 Electron preload 提供 `window.gloom`，不能在普通 Web 页伪造这个对象。 |
| `packages/desktop/src/renderer/src/desktopPlatform.ts:createDesktopPlatform` | 原 160 成员平台入口及原浏览器/沙箱平台 | 仅实际 Electron renderer 使用；当前 Web/Pocket 与 Swift 的能力分支保留。原 Main/preload 必须同时存在，不能只复制这个前端对象。 |
| `packages/desktop/src/host/index.ts` 的 `createLocalServices` 装配点 | 后续原 WindowHostController、attachment、Extension 门面及 Main 通讯 | 换成当前 Natsum 原服务 registry 的同实例 IChannel collection。还需真实私有 `AppControlServiceHandle`、`PluginUserOptionsReader`、credential/provider ports，不能只注册 public proxy。 |

路径表中未重复的前缀均为 `frontend/gloom-app/`。原 Host 的 `createLocalServices` 调用在 `host/index.ts:4236`；原 Extensions 装配在 `:4649`。这两个点之间包含真实会话、terminal、worktree、远程身份与账号作用域，不能用整个原云 `createLocalServices` 替换已经完成的 Natsum owner。

## 扩展、GenUI 与 Plugin UI

- `packages/services/src/extensions/windowHostExtensions.ts:createWindowHostExtensions` 是现成 Node 门面，合计 28 个 Extensions/Views/Grants 成员。它依赖原 Main `extensionHostSupervisor.ts` 的 `electron.utilityProcess.fork`、`MessageChannelMain` 与代际/日志/连接状态。私有 AppControl、UserOptions 与真实 TaskRows/Agent producer 也必须交接。
- `packages/services/src/gen-ui/adapters/service.ts:createGenUiService` 的文档/状态部分可复用 Node 实现，`prepareSandbox` 必须交给原 `registerSandbox`。不把部分 5/6 或空 sandbox 回调计作完整支持。
- `packages/services/src/plugin-ui-bridge` 有原 Bridge 12、Sampling 2、AppTools 4 个成员工厂。Bridge 需要真实 MCP resource/instance 及同一沙箱；Sampling/AppTools 需要内核的真实控制端口。其原工厂的缺省空依赖不代表业务已经对接。
- 原沙箱入口 `packages/desktop/src/main/pluginSandbox/host.ts:installPluginSandboxHost` 依赖 BrowserWindow/session/webContents/ipcMain；`session.ts`、`protocol.ts`、`guestPolicy.ts`、原 preload 与 renderer `plugin-sandbox` 共同维护 partition、CSP、权限和 owner 约束。全部沿用原实现，不另写一个 iframe 沙箱。

## 已有依赖与发行边界

原 `packages/desktop/package.json` 锁定 Electron **44.7.0**，构建入口在 `tsup.config.ts`，包括 main/preload/host、plugin-sandbox alias/GenUI 与独立 extension-host。独立 runtime 已按 `docs/electron-runtime-lock.json` 固定在 `runtime/deps/electron/darwin-arm64`；不修改 npm Electron 安装目录或全局程序。

## 隐藏窗口工程验收规则

工程入口只使用临时 profile 与合成 workspace，将 Electron 的 userData/sessionData/logs 及沙箱持久分区限制在该临时根。实际运行原 preload、原 sandbox registry/protocol/CSP 与原 Main owner；外部网络请求拒绝并计数。验收不触发用户麦克风、剪贴板、原生对话框或任何模型请求，不读取现有应用的数据库，也不启动第二个真实 Natsum 实例。

preload 必须把普通 JavaScript 依赖编入原源码产物，因为 sandbox 的受限 require 不能加载任意 npm 包。ExtensionHost 同样编入原 MCP SDK；Main 的原生依赖继续显式外置并从已锁定的本地依赖闭包解析。未知依赖与未接上的 Main/Host 入口必须报错，不用伪造窗口或成功回调代替。

独立源码适配位于 `backend/natsum-electron`。`host-registry.mjs` 使用同一 Natsum 原 IChannel owner，加上原 AppControl、Extensions/Views/Grants、GenUI 和 Plugin UI 工厂；它要求真实 Main MessagePort、Sandbox 注册桥及原 Controller taskRows。`owner-transport.mjs` 只接受 OS 用户独占的本机 owner receipt，并经私有 capability 验证 PID/工作区；capability 不进入 renderer、ExtensionHost、公开目录或远程 Source 进程。

真实隐藏窗口的原 preload/沙箱专项 1 项通过；隔离 NativeServer 与真实 ZCode CLI 插件目录经真实 UtilityProcess、原 Supervisor 和原 ExtensionHost 的两代重载/日志/退出专项 1 项通过，模型推理请求为 0。工程记录见 `reports/electron-original-owner-validation.json`。后续产品入口专项还实际运行原 `main/index.ts`、`host/index.ts`，验证主页面渲染、原 Main IPC、Host ready 和真实 MessageChannel 上的 canonical Project/原 GenUI 服务。

原 Host 不止一个服务工厂：它还含独立 tasks/session 数据库准备、Cron/OffPeak repo 和 Source Manager。适配必须确认现有 Natsum 存储与调度的唯一 owner，不能直接启动第二份写入/调度图。Main 的原灰度 client config、云推送和 CDN 启动副作用也要明确隔离；缺失的云业务继续返回真实集成错误。

Main/Host 的 settings 私有端口复用原同实例 CAS 写队列。由于 JSON 会丢弃 `undefined`，`setting.update` 私有传输以 `[setPatch, expectedAccountSettings|null, clearFields]` 保留清字段语义；服务端用原 schema 验证后恢复 `undefined` 再调用原 owner。此端口不扩展公开服务目录。

原平台与 sandbox 源码可以降低重复实现成本；它们不会自动补齐 OAuth、ConversationShare、OffPeak、Feedback 等原云端业务，也不会使其他内核突然兼容 Gloom 专属控制协议。这些缺口继续列在接口 matrix。

## 产品入口与打包交接

源码入口为 `backend/natsum-electron/bootstrap.mjs`，由锁定的 Electron 44.7.0 执行。构建顺序：

```sh
node backend/natsum-core/build-services.mjs
node backend/natsum-electron/build-bootstrap.mjs
node backend/natsum-electron/build-renderer.mjs
```

`build-bootstrap.mjs` 复用原 Main、Window Host、预装工具 worker、原 preload/ExtensionHost/sandbox 源码。Main/子进程只在私有 composition seam 调用当前 canonical Natsum owner；子进程 wrapper 先装本地依赖解析钩子，再载入原 bundle。源输入 SHA256 位于 `dist/bootstrap-build.json` 与 `dist/original-owners.json`；GenUI 静态资源原 manifest 哈希/许可及 `docs/electron-gen-ui-assets-lock.json` 同时保留。没有启动第二套 tasks/session SQLite preparation、Cron/OffPeak scheduler，也没有新增账号数据库。

`build-renderer.mjs` 单独生成 `backend/natsum-electron/dist/renderer`。分发时复制到 `frontend/gloom-app/natsum-web-dist/assets/electron`，保留普通 Web/Pocket 页面。Main 固定从 canonical owner 的 `/assets/electron/natsum.html` 加载；原 sandbox 使用独立 `dist/sandbox-renderer`、`dist/plugin-sandbox`，不能只复制主 HTML。

Mac 产品启动必须先复用既有 `packaging/desktop.py --json` 的 immutable core/kernels 提取、端口 5279、工作区与进程锁，再调用 runtime.describe 使既有 Node owner 发布 `features/source-owner.json`，将 receipt 绝对路径作为 `NATSUM_ELECTRON_OWNER_FILE` 传入 bootstrap。这样网站管理员 Pocket 与本机保持同一实例。源码直接启动允许沿现有 Source owner launcher 在没有 owner 时准备实例，端口不固定；不能把这种源码默认当作已安装 App 的替代启动器。

包内必须包含 `backend/natsum-electron` 完整运行树、现有 `natsum-core/src`/`natsum-source-server`、canonical Native 后端及 frontend package.json；外置依赖从 `dist/bootstrap-build.json` 的 runtimeDependencies 收集 bare npm 根包再递归其实际闭包，排除 electron、node: 和相对模块。平台 native optional 包需要按实际目标随包，不能把 Mac keyring/.node 带进 Linux 冒充可用。Electron 本体按独立 runtime lock 携带。

账号 cookie 只在原 Main 的真实 Cookie jar 和可信 Window Host 私有通道中传递；renderer、ExtensionHost、公开目录与远程 Source 不接收本机 capability。Main 的 setting/Credential/Automation/OffPeak 私有端口均指向 canonical 同实例 owner，settings 清字段保留原 CAS 语义。新的 natsum:// scheme 由原 deep-link owner 验证；Mac CFBundleURLTypes 需 CFBundleURLName=Natsum、CFBundleURLSchemes=[natsum]、CFBundleTypeRole=Editor，不注册 gloom://。

仍明确保留的边界：完整 Natsum data_root 迁移 owner 尚未接通，修改为不同路径会真实拒绝；额外预装工具/远程 Source immutable archive 缺 Deek 镜像时保留原诊断，不自动下载原 CDN；bundled Chrome extension 资源尚未并入这份 Main；原云端 OAuth/OffPeak/Highspeed 等业务不能因 Main 已启动而计为完成。隐藏专项不操作剪贴板、麦克风、用户目录、真实远机或模型。

## 最终 Browser 反向链验证

`host-browser-executor.mjs` 仅登记原 Window Host 已有的 `browserControlMainBridge`，经 capability-only `electronHost` 的 browser.register/poll/respond/unregister 传递原 list/execute 请求。NativeBrowser 维护实际 actor/account/workspace 的唯一物理 Host 与相关请求；换号撤销旧 lease，多窗口歧义明确失败，不创建替代浏览器引擎或业务调度队列。完整原 ZCode → 官方 NodeRepl → 原 BrowserList/BrowserExecute → 原 Main BrowserGuestManager/CDP → 自有页面 → 原 Playwright DOM snapshot → 结果返回专项 1/1 通过（7.041s），全部模型 HTTP 为合成 fixture，没有真实模型或用户浏览器操作。

旧主壳 DOM 存在不能代表产品已连通。专项实际发现 Electron 独立构建只改 define、未在加载原 Vite config 前启用 embedded 模式，HTML 的 CSP 仍为 connect-src none；已在 build-renderer 设置 NATSUM_FILES_EMBEDDED=1 后读取原 config，保留同源 self，不放任意网络。最终验收等待原 onboarding 完成与真实 Composer/runtime，并验证 models/settings/runtime 三个原生根路径均 200、HTTP 404/异常 Handler 均为 0。普通 Web/Pocket 构建策略不改。

Playwright 原 Main 动态 createRequire.resolve 不出现在 esbuild external graph，发行闭包须另含既有 playwright-core 1.59.1（Apache-2.0）。源码运行只在原 playwrightInjectedScriptSource 的 require 装配点允许从既有 frontend package 路径解析；继续读取原 generated source 和原完整性校验，不能用自写 DOM mapper。

fixture 明确阻断原首次运行的一条 Deek client/configs metadata 请求，记录为自站请求被阻止，没有将它宣称为全 HTTP 无错误；生产该原 v1 alias 由网站同 PublicationOwner 承接。
