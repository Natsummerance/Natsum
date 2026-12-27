# Natsum

Natsum 是带图形界面的编程 Harness。Gloom 提供主窗口、聊天、导航和设置，Dumps 提供工具时间线、团队、模式和用量组件。Natsum 源码负责工作区、账号、权限、执行器适配、持久运行与远程入口；修改本仓库后重新构建即可更新这些功能。

[下载安装包](https://github.com/Natsummerance/Natsum/releases/latest) · [DeekSuck 与国内下载](https://ai.iphone5.cn) · [安装和发行说明](packaging/README-public.md) · [0.2.18 会员远控实测](reports/natsum-0.2.18-pocket.md) · [0.2.16 七核权限实测](reports/natsum-0.2.16-modes.md) · [0.2.15 实测与截图](reports/natsum-0.2.15-integration.md)

## 从源码启动

使用 Node.js 24、pnpm 和 Python 3.11+。首次恢复构建来源与前端依赖：

```sh
python3 packaging/restore-source.py
cd frontend/gloom-app
pnpm install --frozen-lockfile
cd ../..
python3 scripts/run_local.py --build --workspace /path/to/workspace --port 5197
```

打开 [本机工作台](http://127.0.0.1:5197/)。`--workspace` 是允许模型访问的目录；`--state-dir` 应位于工作区之外；`--no-history` 只保留本次进程状态。修改源码后使用 `--build` 重建，已有构建产物不会自动反映代码改动。本机模型默认连接回环端口 8000，DeekSuck 默认连接 `https://ai.iphone5.cn`，可用 `--deeksuck-url` 指定自己的站点，`--no-account` 关闭账号入口。页面启动不加载或切换模型。

上面的命令恢复 UI、公共服务及源码适配器；完整原生内核运行依赖另按[发行构建说明](packaging/README-public.md#源码与构建)恢复，或从同版本安装包提取经 SHA-256 校验的 `kernels.tgz` 到本仓库。源码包不含账号、模型、聊天、`runtime` 状态和个人配置。打包输入白名单见 [source-manifest.json](packaging/source-manifest.json)。

## 自动路由和模式

「自动路由」先检查内核是否就绪、当前预设和本轮需要的能力，再应用同一供应商、模型和任务的路由规则。选择「模型自主选择」时，当前模型只能从符合条件的内核中选择。没有可用选项时会保留草稿。手动选核保留你的选择。

- 用 `/plan` 或输入框的计划入口开始规划。计划期间只读，退出后恢复原权限。Pi 和 DSH 极简预设不提供原生计划，主动切到这些选项会退出计划并保持只读。
- 开启团队功能后，明确要求“创建一名子代理”或 `swarm it` 的自动路由任务只会分给支持团队的内核。手动选核和已关闭的团队设置保持原样。
- 切换权限后立即发送，输入框会等后台确认。另一个窗口已经改过权限时会保留草稿，需核对后重发。
- 用 `/goal` 设置会话目标。无匹配规则和实测偏好时优先使用内核原生的目标机制。暂停、继续等操作按当前目标所属内核显示。
- 工具行按实际动作汇总。展开可看每一项结果，审批和待回答的问题单独保留。桌面与 Pocket 共享同一回答状态。

各内核的[原生权限与计划对照表](reports/natsum-0.2.16-modes.md#各内核的实际配置)列出三档授权、对应工具集和原生模式。工作区修改仍遵循当前审批设置。选择完全权限后，内核可在工作区之外修改文件，请只在信任的项目中使用。

## 原生内核与共享会话

Pi、ZCode、Codex CLI、DSH、OpenCode 和 Loop 的原生 CLI 及必要文件搜索工具随发行包提供。Claude Code 提供可选适配器，发行包不包含专有 CLI／SDK。桌面端若提示「首次选择时下载」，手动选择将从 npm 官方源取得锁定版本，自动路由和 Pocket 仅使用已就绪内核。许可与认证要求见 [NOTICE](NOTICE.md)。DeekSuck 账号提供本站允许的模型服务，不等于第三方商业产品授权。

原生内核负责自己的工具循环、上下文和会话。Natsum 为同一 GUI 会话保留持续的原生执行进程，公开当前内核支持的能力，通过权限桥接约束工作区与工具操作。公共层提供审批、问题交互、MCP、计划、目标、工作流和协作接口；不同上游的能力范围仍有差异。共享 API 不代表所有上游功能都已移植。

模型请求由本机服务拥有，运行、事件序号和终态写入 SQLite。桌面与手机订阅同一运行记录，断网、关页或刷新后续读已有事件；重新打开页面不会重新提交模型请求，取消须显式操作。归档保留运行，永久删除检查活动任务并阻止旧会话事件重新写回。

| 入口 | 用途 |
| --- | --- |
| 主侧栏和输入框 | 会话、草稿、模型、思考档位、内核与权限。 |
| 工作区工具 | 原版 Gloom 文件和终端面板、工作流、团队、运行记录。 |
| 设置 | 插件、本机服务、账号、技能、命令、记忆与自动化。 |
| 权限与 MCP | 同一授权工作区内的文件和工具操作；计划模式与只读子代理保留约束。 |

## 9B 压缩、标题与 Pi 设置

原生内核继续决定压缩切点、检查完整摘要并写入自己的 checkpoint；辅助请求统一交给现有 `qwen3.5-9b-abliterated-4bit` 服务。默认摘要输出 32,768 token，分段管线容量 2M，模型原生窗口 262,144。服务按请求加载自己的 9B 子进程，结束后释放，不切换正在使用的聊天模型。标题也使用同一个 Broker 和工作槽，复用已有标题 worker；自动标题不会覆盖用户改名。

本机模型使用已有的本机 9B 服务，本站模型通过同一 DeekSuck 会员会话使用本站 9B。客户端不自动下载辅助权重；辅助失败时保留原会话与标题，不改用主模型重复压缩。断线请求仍受服务端生命周期保护。

Natsum 只读取 Pi 的安全模型投影，按模型与端点匹配窗口、输出预算和支持的思考档位，不导出 Pi 密钥。后端 `settings.max_tokens` 是默认值，不能冒充硬上限：请求级输出按 Pi `maxTokens`，仅受真实物理窗口和明确硬限制约束；界面保留后端物理窗口和原默认值。当前三款 Qwen4 为窗口 486,400／输出 262,144，Flash 为窗口 258,048／输出 129,024；修改 Pi 配置后按实际值读取，不改全局模型设置。

接口、复用来源和失败处理见 [9B 辅助与 Pi 预算](docs/9B辅助与Pi预算.md)。

## 账号与 Pocket

本机工作台可免登录使用已经加载的本地模型。登录 DeekSuck 后，模型目录和推理请求使用当前会员会话，沿用本站计费，无需另填 API Key。退出账号或禁用远控会断开该设备的远程绑定。

1. 在电脑登录 DeekSuck，选择本站模型。客户端通过内置 Chisel 向网站发起连接。手动关闭过远控时，请先在电脑重新启用。
2. 在手机用同一账号打开 [Pocket](https://ai.iphone5.cn/natsum/)。普通会员有一台已启用且在线的设备时会直接进入。多台设备或设备离线时，从网站「我的 Natsum」选择设备。本站管理员 ID 1 从同一入口直连站点主机，也可在设备列表打开自己的其他电脑。
3. 手机上可以继续桌面会话、查看进度和回答待处理的问题。退出手机网页只结束该网页的控制。电脑切回本地模型、退出账号或禁用远控时，同账号的设备隧道会断开。站点主机的管理员直连独立运行。

在同一个系统用户下换绑 DeekSuck 账号时，本机保留工作区和会话历史。**新绑定的账号可以通过 Pocket 操作这份本机工作区，查看已有会话。** 原账号的设备链接和授权立即失效。手机切换账号或设备时，草稿、最近命令和界面状态分开保存。

手机断网后重新连接时，会读取桌面最新权限和计划状态。计划期间工作区只读，退出后恢复原权限。Pi 没有原生计划入口。

独立 LAN／直连入口复用 [DSH Pocket 网关源码](backend/natsum-pocket/README.md)，默认端口 7320，沿用设备配对与 PWA；网站同账号设备入口直接连接已绑定的 Natsum 后端。DSH 本身的独立 PWA 使用 [dsh.iphone5.cn](https://dsh.iphone5.cn)，与 Natsum 设备绑定分开。

## 来源与验证边界

[固定来源](docs/上游来源.md)、[原生运行时锁](docs/runtime-lock.json)、[Pi 完整 CLI 依赖](docs/pi-runtime-lock.json)、[ZCode 发布运行时](docs/zcode-runtime-lock.json)和 [Chisel 锁](docs/chisel-runtime-lock.json)分别记录来源。Natsum 适配与业务代码直接保存在仓库；部分上游运行时使用固定的官方发布文件。Dumps 目前包含固定的浏览器插件快照及对应源码，普通 `--build` 会重建接入层并使用该快照，不等于从全部 Dumps TypeScript 重新生成所有插件。ZCode 官方发布 CLI 与并行源码快照也不宣称逐字节等同。

[0.2.18 验收记录](reports/natsum-0.2.18-pocket.md)分别列出正式站点、隔离测试站点和安装包的验证范围。macOS 已在 Apple Silicon 上启动和执行模型任务。Windows 和 Linux 已检查安装包内容，仍需在目标系统上安装验收。Windows 要求 WSL 2。

- [服务端接口和权限](backend/natsum-service/README.md) · [工作流范围](backend/natsum-workflow/README.md)
- [Gloom 源码](frontend/gloom-app/) · [Dumps 对应源码](frontend/references/dumps/) · [Dumps 接入层](frontend/dumps-host/)
- [发行检查](packaging/audit-release.py) · [运行恢复测试](backend/natsum-service/test_runs.py) · [远控绑定测试](backend/natsum-service/test_remote.py)

Natsum 原创代码采用 [Apache-2.0](LICENSE)，上游组件保留各自许可，见 [NOTICE](NOTICE.md)。
