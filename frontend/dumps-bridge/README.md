# Dumps 前端宿主适配

> 此文记录前期设计与当时的接入状态。最新可用功能、实测与限制见[本机集成验收](../../reports/本机集成验收.md)。


## 会话模式与权限控件

`src/mode-controls.tsx` 导出 `DumpsModeControls` 与 `DumpsModeAdapter`。宿主可将控件作为插件贡献注入自己的会话输入区：

```tsx
<DumpsModeControls adapter={realSessionModeAdapter} />
```

`adapter` 提供稳定的会话快照及订阅，并按实际能力提供 `exitPlan`、`selectPermission` 和 `mutateGoal`。快照的具体类型见源码；它不应自行推测连接、权限或会话状态。`getSnapshot` 在数据未变化时必须返回同一对象，服务对象或快照变更后需通知订阅者。无 adapter、断线或缺少相应服务时，显示未连接状态或禁用已有控件；不得传测试样例代替真实数据。

此入口通过原生 Cordis `Context`、`SlotRegistry` 和 slot renderer 注册和渲染原版 `PlanChip`、`GoalBar`、`PermissionSelect`，沿用原版中文、目标行为和高权限确认。适配器负责把后端 `plan`、`goal.goal`、目标 activation 和权限目录投影到 `ModeSnapshot`；目标 activation 必须携带与目标匹配的 `id` / `revision`，命令必须由服务执行权限检查及目标版本比较。调用前桥也核对连接、会话、权限目录和目标版本。Plan 和 Goal 均无活动投影时，上游控件不显示，不能凭此断言服务真正处于 `default` 模式。

这是原生控件及其数据接线，**不是完整的 `ui-plan`、`ui-goal`、`ui-permission-presets` 插件**：计划文档和审阅、目标命令及输入事件、权限设置和斜杠命令目录尚未装配；后端状态源、命令、跨会话隔离、持久化也尚未接通。Natsum 独立 Web 入口已将其注入侧栏插件区，当前没有提供真实 adapter，显示未连接。将完整插件以其原来的 `apply/inject` 运行，仍需真实会话、远程、事件、配置和资源服务等依赖，不能以模拟服务宣称生产接入。

使用下方的相同 Vite aliases。可执行独立最小验证：

```sh
python3 frontend/dumps-bridge/tests/modes-smoke.py /绝对路径/到/宿主/node_modules
```

测试使用现有宿主依赖和测试替身，实际打包上游组件及其依赖，并验证 plan 退出、目标暂停与版本参数、权限选择、高权限确认、默认投影和断线禁用。未验证真实后端或完整插件。

Natsum 独立开发服务已启动时，也可执行 `node frontend/dumps-bridge/tests/modes-browser.cjs`。该检查使用隔离 Chrome、拦截外部和 API 请求，展开插件区域并验证断线状态及无虚构计划/目标；可通过 `NATSUM_TEST_ORIGIN` 指向其他本机端口。

## 独立文件树

`src/workspace-tree.tsx` 导出 `DumpsWorkspaceTree`，在实际目录服务存在并且第一次读取成功后，使用上游的 `FileTree`、Cordis `Context`、`SlotRegistry`、factory 和 slot renderer 画文件树。它只安装明确为空的 Session scope，不冒充真实会话，也没有加载完整 `ui-sidebar-files` 插件的搜索、监听和预览功能。没有服务或工作区时显示断线状态；请求失败显示错误，不构造空目录冒充结果。`src/file-tree.tsx` 还导出直接接收上游 `FileTreeInput` 的受控组件。

宿主可注入兼容 Gloom `IFileService.readdir` 的真实服务，并用选择回调连接预览：

```tsx
<DumpsWorkspaceTree root={workspacePath} service={realFileService} onOpen={openRealFile} />
```

不提供 `root` 或 `service` 可显示断线状态。读取和预览仍受宿主服务本身的工作区范围、权限和传输机制约束；此桥不提供文件系统或后端。当前组件的路径处理主要面向使用 `/` 的路径，Windows 路径仍需实机适配验证。

Vite 配置需将以下 aliases 放入 `resolve.alias`，`createRequire` 应基于宿主 Vite 配置所在文件，确保 React 与宿主使用同一实例；宿主需提供 `react`、`clsx`、`zustand`、`immer`、`use-sync-external-store` 等依赖：

```js
import { createRequire } from 'node:module'
import { dumpsFileTreeAliases } from '<实际相对路径>/dumps-bridge/vite.mjs'
const alias = dumpsFileTreeAliases(createRequire(import.meta.url))
```

原始样式使用 `--dsw-*` 主题变量；宿主应映射其深色主题，并确保允许从该工作区读取 `references/dumps` 和 `dumps-bridge/upstream`。浏览器服务、搜索、文件预览、监听等仍需单独接入。

验证命令（需要宿主已安装 Vite、React、React DOM、jsdom 和上述运行依赖）：

```sh
python3 frontend/dumps-bridge/tests/smoke.py /绝对路径/到/宿主/node_modules
```

脚本在临时目录构建真实源文件，检查产物中的 React 核心模块只有一个，并使用测试替身验证断线、目录加载、展开和文件打开回调。它不验证真实服务或完整 Web 应用。

独立 Natsum Web 入口已在 `../gloom-app/packages/web/src/natsum-offline.tsx` 将 `<DumpsWorkspaceTree />` 注入侧栏；Vite 配置位于 `../gloom-app/packages/web/vite.natsum.config.ts`。该入口尚无真实工作区服务，因此目前只显示断线状态。正式入口构建命令（从 `frontend/gloom-app/packages/web` 执行，使用已有依赖）：

```sh
../../node_modules/.bin/vite build --config vite.natsum.config.ts --outDir /tmp/natsum-offline-build --emptyOutDir
```

独立 Natsum Web 完整构建成功，sourcemap 确认包含上游 FileTree、Cordis 和模式宿主源码，React core 与 React DOM client 各只有一个源路径和产物 chunk。文件服务代理仍由其单独接线和验收，不能以此构建证明真实服务已可用。

## 完整应用实验性桥

`src/index.tsx` 提供 `DumpsEmbeddedRoot`。调用方必须注入来自同一版本真实 Dumps 构建的 `AppWebEntry`、该构建的 `ui-react` 模块行实际提供的 React 实例、以及真实连接检查函数。桥接直接调用上游 `AppWebEntry.run()`，由上游负责模块表、Cordis Loader、插件 slots 和 UI renderer；没有复制或伪造插件输出。缺少 runtime 时界面明确显示未配置；启动前检查 React 身份、原生启动清单和模块加载器。

```tsx
// 仅示意接线；以下 runtime 必须由实际构建和连接层提供。
<DumpsEmbeddedRoot runtime={realDumpsRuntime} />
```

完整应用桥尚未接入：当前没有可用的 `realDumpsRuntime`、启动清单或 Dumps RPC 连接。接入前仍需：

1. 按原项目构建 client modules 和 staticLinked store，提供 `__ModuleLoader__`、`__DUMPS_BOOT__` 和所需 bundles、资源、CSS；原生 `AppWebEntry` 的模块加载器在同一页面只能 `create` 一次。
2. 重建或替换 `@dumps/dumps-client-ui-react` 行，使其平台模块实际引用 Gloom 的 React、React DOM 和 JSX runtime，并将可验证的同一 React 实例传给桥接。仅 Vite dedupe 不能约束已独立打包的动态模块；盲目向 `platformReact` 传宿主 React 也不能证明平台行的真实身份。上游声明 React `^19.3.1`，与 Gloom 实际版本的兼容性尚未验证。
3. 实现与真实 Natsum 服务通信的 Dumps RPC/transport 适配及连接探测，核对权限、会话与资源语义。不能使用虚构数据宣称功能已接通。
4. Dumps 的 `AppWebEntry` 不支持取消启动；卸载时桥接等待启动 Promise 结束再释放，若上游永久等待，资源可能一直滞留。原模块加载器一旦使用，重新挂载需要完整重新建立页面级 bootstrap。React Strict Mode 首次效果回放由延迟启动规避，不能解决后续页面内重新启动。

上游快照在 `../references/dumps`。本目录 `upstream/` 补充浏览器侧 Cordis、Cosmokit、workspace-path、package-manifest 源码，`snapshot.json` 逐文件记录原工作树 SHA-256；这只是部分依赖，不是完整应用构建闭包。`@dumps/cordis-plugin-loader` 源码依赖 Node 的 `node:module`、`node:fs` 等，未当作浏览器安全依赖复制；需要研究上游实际构建替换或独立适配。

完整应用桥验证：独立 TypeScript 严格检查通过；使用 React/jsdom 和测试替身验证 Strict Mode 只启动一次、未结束启动的卸载会延后释放。这些测试没有加载完整原生插件树、未测试真实 RPC 或运行完整 Dumps 界面。
