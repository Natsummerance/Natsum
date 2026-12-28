# Natsum 的 Gloom 工作流

本机工作台有两个入口。「顺序步骤」在当前聊天里依次运行 1–8 条提示。「Gloom 工作流库」可编辑、导入和导出原版 `.dwf.ts`，使用原 Gloom 的定义卡、元数据编辑器、因果图、运行时间线和事件归并器。定义检查、参数默认值及验证来自 Gloom 源码，类型检查、静态分析、降级编译、执行调度和事件来自本项目的 ZCode 副本。固定来源与许可见 [SOURCE.json](SOURCE.json)、[ZCODE-LICENSE](ZCODE-LICENSE) 和 [Gloom 许可](../../frontend/gloom-app/LICENSE)。

## 在工作台使用

1. 在工作流库检查定义、参数、阶段和角色。可以导入[双角色审阅](../../examples/workflows/review.dwf.ts)或[只读命令统计行数](../../examples/workflows/line-count.dwf.ts)。检查和保存定义不会运行脚本或请求模型。
2. `files.*`、`git.*` 和文件产物只能读取已授权的工作区。手动审批时，运行前确认脚本声明的只读命令。角色工具沿用会话权限，计划期间保持只读。
3. 启动工作流后，原调度器管理角色之间的数据传递、结构化回复校验和阶段事件。面板展示运行时间线、报告、返回值以及可下载的 Markdown 和文件。保存的任务通过宿主日志恢复，存在未确认的工具副作用时不自动重放。

## 宿主接口和边界

桌面版自带 Node.js 24。源码构建用 `node backend/natsum-workflow/build.mjs` 编译原版执行器，复用 Gloom 项目依赖。Windows 和 Linux 还需准备[随 Pi 发布的依赖](../../docs/pi-runtime-lock.json)。启动命令为 `node backend/natsum-workflow/runner.mjs`。

宿主通过 stdin/stdout 发送单行 JSON，`id` 是幂等键。`inspect` 返回原版诊断、元数据、因果图和脚本摘要。`start` 只接受固定的 `sequential-v1` 或已检查且摘要一致的 `gloom-dwf-v1`。宿主以 `resolve` 或 `reject` 回复 `model_request`，用 `poll` 读取进度，`cancel` 中止当前运行。

- macOS 使用系统 Seatbelt 与 Node 权限控制。Windows、Linux 在独立的限权 Node 进程中加载哈希已核对的 QuickJS WebAssembly。原版 Gloom `childMain` 负责消息和停滞检查。脚本在 WebAssembly 内执行，没有环境变量、文件描述符、网络、外部程序或模块加载器。隔离组件缺失或校验失败会中止运行。
- Windows、Linux 上的脚本堆限制为 96 MiB，单次连续计算限时 5 秒。等待宿主回复不计入单次计算时限。所有平台动态工作流整次运行上限为 30 分钟。
- 文件、搜索和 Git 由宿主处理。脚本内的 `world.run` 仅接受静态声明的 `pwd`、`wc`、`head` 和 `tail`，无 shell、管道或重定向。文件内容先通过工作区校验，再以快照传给 macOS 系统命令或 Windows、Linux 内置的计数与截取操作。即使会话为完全权限，工作流脚本也不获得任意命令执行权。
- Markdown 产物上限为 256 KiB，既有文件产物上限为 1 MiB。执行中补写 `hole` 和逐角色联网预算暂不支持，检查定义时会说明原因。

## 隔离测试

下面的测试创建临时项目并运行真实执行器。角色回复使用固定字符串，不请求模型。第二条命令还可传入已展开的应用源码根目录。

```sh
node --test backend/natsum-workflow/test-runner.mjs backend/natsum-workflow/workspace-io.test.mjs backend/natsum-workflow/workflow-run-command.test.mjs
node tests/natsum-workflow-portable.mjs
```
