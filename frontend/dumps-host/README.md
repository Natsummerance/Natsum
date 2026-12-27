# Gloom 中的 Dumps 插件

Natsum 只有一个 Gloom 界面。启动时，`NativeDumpsProvider` 通过 ES 模块加载 Cordis 和 113 个固定版本的原版客户端插件。插件在 Gloom 的 DOM 插槽中渲染，复用原组件、原版 slot registry 和会话投影。静态资源目录 `/assets/dumps/` 无独立页面。

| Gloom 位置 | 原版组件 |
| --- | --- |
| 协作任务 | Agent Teams 的 TeamBoard |
| 任务时间线 | Timeline 的任务树、报告、优先级和批注 |
| 工作区变更 | Forge 的 ChangesTab、本地提交和差异 |
| 输入区统计 | Gloom 集成的 Dumps StatsPills |
| 插件设置 | Cordis 实际状态、依赖、只读检查目录及可选插件启停 |

`DumpsNativeSlot` 也可挂载原版详细统计视图。界面按需装载各个插件视图。可选插件停用后，Cordis 会释放相关组件与订阅。

## 会话统计

Gloom 的「统计」和「轨迹」使用同一份 Dumps 会话事件。模型调用按 callId 去重，按 toolCallIds、步骤号和实际时间关联工具。每步只记录该次调用的计时与分桶用量，每轮上下文取最后一次有计量的请求。旧记录若只有整轮用量，只在末步展示一次。实时事件逐步追加，已完成的步骤必须有对应的 assistant/message 和 step/end，重新打开同一会话应得到相同统计。

## 运行与隔离

每个 Natsum 实例使用私有 MessageChannel、内存存储和受限浏览器对象。组件和样式进入 Gloom 中各自的 ShadowRoot，模型、权限、历史和工作区服务由 Natsum 统一处理。主页面的 fetch、浏览器存储和 DOM 事件继续由 Gloom 持有。宿主只接收随项目固定和检查过的插件。云服务、桌面专用操作和任意动态脚本不在此接口的执行范围内。

## 来源与验证

在本目录运行 `node snapshot.mjs /path/to/Dumps` 可从已有上游构建产物更新快照，修改手写桥接脚本后运行 `node embed-build.mjs`。脚本复用 Gloom 已安装的 esbuild。`public/inventory.json` 保留上游修订、每个模块及资源的 SHA-256、同页 ESM 分块与运行文件的哈希。原版 MIT 许可见 `public/LICENSE-Dumps.txt`。

运行 `node audit.mjs` 可用临时 Chromium 和合成数据核对插件激活、原生插槽、工具状态、会话切换、全局对象隔离，以及页面只存在 Gloom 的输入框。结果写入 `audit.json`。可通过 `CHROME` 指定浏览器可执行文件。
