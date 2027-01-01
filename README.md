# Natsum

Natsum 把七个编程内核接到同一个桌面工作台。Gloom 提供主窗口、聊天、导航和设置，Dumps 提供工具时间线、团队、模式和用量组件。Natsum 负责工作区、账号、权限、内核切换、任务记录和远程连接。

[GitHub 下载](https://github.com/Natsummerance/Natsum/releases/latest) · [DeekSuck 概览与国内下载](https://ai.iphone5.cn/#overview) · [安装和发行说明](packaging/README-public.md) · [知识库与检索](docs/本机知识库与检索.md)

## 安装与首次启动

0.2.22 的桌面安装包自带 Electron、Python、Node.js、Git 和搜索工具。普通用户下载对应平台的文件即可，无需准备源码构建环境。

| 电脑 | 选择与启动 |
| --- | --- |
| macOS 13.5 及以上 | Apple 芯片选 `macOS-arm64.dmg`，Intel 选 `macOS-x64.dmg`。将 Natsum 拖到「应用程序」后打开。 |
| Windows 10 及以上 x64 | 运行 `Windows-x64-Setup.exe`，安装后可从开始菜单启动。无需 WSL。 |
| Linux x86_64 桌面 | Debian 12、Ubuntu 22.04 及后续兼容发行版可选 `.deb`。通用 `.tar.gz` 要求 glibc 2.35+、libcurl4、GTK 3 等桌面库及可用的用户命名空间。 |

打开后选择项目。已有本地模型服务可以直接使用。使用本站模型时，登录 DeekSuck 并选择账号可用的模型。也可在「模型设置」添加个人 API。应用不附带模型权重。新会话默认允许工作区内修改，已有权限设置保留。

桌面端启动后和运行期间会自动检查更新，也可在菜单中选择「检查更新」。0.2.19 及后续版本可检测和下载本版。旧界面提示「显示安装包」时，打开校验后的文件完成这次安装。0.2.18 的 Windows、Linux 用户需手动安装一次新版。Windows 旧版数据仍保存在原 WSL 发行版内，不会自动迁移。Mac 旧版若检查失败，可手动安装对应架构的 DMG。详见[版本更新与签名](packaging/README-public.md#版本更新与签名)。

## 本机资料与联网检索

从输入框的「＋」选择「知识库」。可添加文件、文件夹、笔记或网址，选定资料后在会话里提问、整理时间线或比较写作风格。点击引用可回到章节、页码及原文。告诉模型作品名、来源和范围，它可以自己比对候选、选择原著目录、收集指定章节。也可以直接给出目录链接。

普通搜索、下载和写作不会自动建库。需要保存时，直接说明“建一个资料库”或“把这份资料存入指定知识库”。新库可在本轮使用。以后要持续参考它，在会话中手动选择即可。选中的资料默认仅供参考，需要限定来源时可以说“只根据这些资料回答”。

给出题材和范围即可让模型跨站试读、选材和建库。新会话可以点名资料库，或用「用于对话」保留勾选来源与章节范围。

- 选「文风」查看有出处的写法样例，点铅笔可对照草稿。选「拓展」对照多处证据，循线索继续检索。两者均在本机计算。
- 大型 UTF-8 纯文本、Markdown 和 JSONL 使用磁盘分片索引。大小限制、检索策略与留出章节测试见[本机知识库与检索](docs/本机知识库与检索.md)。
- 同一系统用户的七个内核共用本机资料。Mac 和 Linux 默认保存在 `~/.natsum`，Windows 可在「设置 → 常规」更改位置。切换 DeekSuck 账号会保留本机资料。选用远程模型时，本轮引用的片段会发给该模型。
- 全文检索可离线使用。检索设置会识别本机 Qwen3 服务，也可单独安装 E5-small FP32 和 Tor。安装桌面应用时不会下载这两个插件。
- 「浏览器控制」默认使用内置浏览器，可在其中登录网站。「电脑控制」支持 macOS 和 Windows，需要在本机启用。手机端无法代开这些权限。
- Windows「常规」可分别移动应用、会话与知识库、插件。更换位置时保留原有工作区。

详见[本机知识库与检索](docs/本机知识库与检索.md)。

## 从源码启动

以下步骤供开发者在项目根目录执行。建议使用 Git、Node.js 24、npm、pnpm 10.33.2 和 Python 3.13，将示例工作区替换为已有目录。

```sh
python3 packaging/restore-source.py
cd frontend/gloom-app
pnpm install --frozen-lockfile
cd ../..
npm ci --prefix backend/natsum-tools --ignore-scripts --no-audit --no-fund
python3 scripts/run_local.py --build --workspace /path/to/workspace --port 5197
```

打开[本机工作台](http://127.0.0.1:5197/)。请将 `--state-dir` 放在 `--workspace` 之外。使用 `--no-history` 时仅保留进程内的会话记录。修改源码后用 `--build` 重建。本机模型默认连接回环端口 8000，DeekSuck 默认连接 `https://ai.iphone5.cn`。可用 `--deeksuck-url` 指定自己的站点，用 `--no-account` 关闭账号入口。打开页面不会加载或切换模型。

这些命令构建界面、公共服务及源码适配器。原生内核、平台运行依赖和桌面发行包另按[发行构建说明](packaging/README-public.md#源码与构建)准备。源码包排除账号、模型、聊天、运行状态和个人配置，参见[源码文件清单](packaging/source-manifest.json)。

## 自动路由和模式

「自动路由」先检查内核是否就绪、当前预设和本轮需要的能力，再应用同一供应商、模型和任务的路由规则。选择「模型自主选择」时，当前模型只能从符合条件的内核中选择。没有可用选项时会保留草稿。手动选核保留你的选择。

- 用 `/plan` 或输入框的计划入口开始规划。计划期间只读，退出后恢复原权限。Pi 和 DSH 极简预设不提供原生计划，主动切到这些选项会退出计划并保持只读。
- 开启团队功能后，明确要求“创建一名子代理”或 `swarm it` 的自动路由任务只会分给支持团队的内核。手动选核和已关闭的团队设置保持原样。
- 切换权限后立即发送，输入框会等后台确认。另一个窗口已经改过权限时会保留草稿，需核对后重发。
- 用 `/goal` 设置会话目标。无匹配规则和实测偏好时优先使用内核原生的目标机制。暂停、继续等操作按当前目标所属内核显示。
- 工具行按实际动作汇总。展开可看每一项结果，审批和待回答的问题单独保留。桌面与 Pocket 共享同一回答状态。

| 权限 | 文件与命令 |
| --- | --- |
| 工作区内修改（默认） | 工作区内的文件修改和受限命令自动放行。写入工作区外的文件需要单独批准，一次只授权本次操作的一个目标。 |
| 只读（手动审批） | 读取和搜索直接执行。每次修改或执行命令都需确认，批准命令不会放开工作区外的写入。 |
| 完全权限 | 取消 Natsum 的工作区写入限制和逐项审批。仅用于可信项目。系统和内核自身的权限仍然生效。 |

计划期间始终只读。切换内核或自动路由时，会话权限继续生效。系统无法提供所需隔离时，受限模式只提供可安全执行的工具，具体见[权限与计划](packaging/README-public.md#权限与计划)。

## 原生内核与共享会话

发行包内置 Pi、ZCode、Codex CLI、DSH、OpenCode 和 Loop。Claude Code 提供可选适配器。首次在桌面端手动选择标有「首次选择时下载」的 Claude Code 时，应用从官方源获取锁定的 Agent SDK。大文件支持断点续传，校验后由随包的 npm 安装。自动路由和 Pocket 仅使用已就绪的内核。第三方许可与认证要求见 [NOTICE](NOTICE.md)。

原生内核负责自己的工具循环、上下文和会话。Natsum 为同一图形会话保留持续的原生执行进程，统一审批、提问、MCP、计划、目标、工作流和协作入口。具体能力取决于当前内核、预设和宿主平台。

本机服务将运行记录、事件序号和最终状态写入 SQLite。桌面与手机订阅同一运行记录。服务仍在运行时，断网、关页或刷新后可以继续读取已有事件，无需重新提交请求。要取消任务请主动停止。归档保留运行记录，永久删除前会检查活动任务。

| 入口 | 用途 |
| --- | --- |
| 主侧栏和输入框 | 会话、草稿、模型、思考档位、内核与权限。 |
| 工作区工具 | 原版 Gloom 文件和终端面板、工作流、团队、运行记录。 |
| 设置 | 插件、本机服务、账号、技能、命令、记忆与自动化。 |
| 权限与 MCP | 文件和工具操作遵守工作区授权。计划模式与只读子代理保留约束。 |

## 项目、最近会话与插件

「项目」保留每个工作区的会话树。「任务」按活动时间列出本机最近会话。点击会回到原项目，归档后从最近列表移除。左下角显示 DeekSuck 账号或登录入口。切换账号不会迁移本机文件。

在「插件市场 → 社区」选择 [Natsummerance](https://github.com/Natsummerance/skills)、[OpenAI](https://github.com/openai/skills)、[Anthropic](https://github.com/anthropics/skills)、[Vercel](https://github.com/vercel-labs/agent-skills) 的技能库，或 [Superpowers](https://github.com/obra/superpowers-marketplace)、[Claude Code](https://github.com/anthropics/claude-plugins-official) 插件市场。打开来源后可以搜索和按项安装。仓库按需同步，不随安装包分发。插件可能运行本机代码，安装前请核对来源。

## 9B 压缩、标题与 Pi 设置

原生内核决定压缩切点、检查完整摘要并写入自己的 checkpoint。辅助请求统一交给现有 `qwen3.5-9b-abliterated-4bit` 服务。默认摘要输出 32,768 token，分段管线容量 2M，模型原生窗口 262,144。服务按请求加载自己的 9B 子进程，结束后释放，不切换正在使用的聊天模型。标题复用同一服务和工作槽。自动标题不会覆盖用户改名。

本机模型使用已有的本机 9B 服务，本站模型通过同一 DeekSuck 会员会话使用本站 9B。客户端不自动下载辅助权重。辅助失败时保留原会话与标题，不改用主模型重复压缩。断线请求仍受服务端生命周期保护。

Natsum 只读取 Pi 的安全模型投影，按模型与端点匹配窗口、输出预算和支持的思考档位，不导出 Pi 密钥。请求输出预算按 Pi 的 `maxTokens` 读取，并受模型物理窗口和明确硬限制约束。界面保留后端的物理窗口及 `settings.max_tokens` 默认值。修改 Pi 配置后按实际值读取，不改全局模型设置。

接口、复用来源和失败处理见 [9B 辅助与 Pi 预算](docs/9B辅助与Pi预算.md)。

## 账号与 Pocket

本机工作台可免登录使用已经加载的本地模型。登录 DeekSuck 后，模型目录和推理请求使用当前会员会话，沿用本站计费，无需另填 API Key。退出账号或禁用远控会断开该设备的远程绑定。

1. 在电脑登录 DeekSuck，选择本站模型。客户端通过内置的 Pocket 通道连接网站。无需另装隧道程序。手动关闭过远控时，请先在电脑重新启用。
2. 在手机用同一账号打开 [Pocket](https://ai.iphone5.cn/natsum/)。普通会员有一台已启用且在线的设备时会直接进入。多台设备或设备离线时，从网站「我的 Natsum」选择设备。本站管理员 ID 1 从同一入口直连站点主机，也可在设备列表打开自己的其他电脑。
3. 手机上可以继续桌面会话、查看进度和回答待处理的问题。退出手机网页只结束该网页的控制。电脑切回本地模型、退出账号或禁用远控时，同账号的设备隧道会断开。站点主机的管理员直连独立运行。

在同一个系统用户下换绑 DeekSuck 账号时，本机保留工作区和会话历史。**新绑定的账号可以通过 Pocket 操作这份本机工作区，查看已有会话。** 原账号的设备链接和授权立即失效。手机切换账号或设备时，草稿、最近命令和界面状态分开保存。

手机断网后重新连接时，会读取桌面最新权限和计划状态。计划期间工作区只读，退出后恢复原权限。Pi 没有原生计划入口。

独立 LAN／直连入口复用 [DSH Pocket 网关源码](backend/natsum-pocket/README.md)，默认端口 7320，沿用设备配对与 PWA。网站同账号设备入口直接连接已绑定的 Natsum 后端。DSH 本身的独立 PWA 使用 [dsh.iphone5.cn](https://dsh.iphone5.cn)，与 Natsum 设备绑定分开。

## 来源与验证边界

[固定来源](docs/上游来源.md)、[原生运行时锁](docs/runtime-lock.json)、[Pi 完整 CLI 依赖](docs/pi-runtime-lock.json)、[ZCode 发布运行时](docs/zcode-runtime-lock.json)和 [Chisel 锁](docs/chisel-runtime-lock.json)分别记录来源。Natsum 适配与业务代码直接保存在仓库。部分上游运行时使用固定的官方发布文件。Dumps 包含固定的浏览器插件快照及对应源码。`--build` 重建接入层并复用该快照，不重新编译全部 Dumps 插件。ZCode 官方发布 CLI 与并行源码快照也不保证逐字节等同。

[0.2.22 验收记录](reports/natsum-0.2.22-integration.md)涵盖按需读写、目标与停止回执、对话内工作流。[0.2.21 验收记录](reports/natsum-0.2.21-integration.md)涵盖[七个内核跨站建库与写作](reports/natsum-topic-library.md)、整书检索、同题试写和分片索引。

[0.2.20 验收记录](reports/natsum-0.2.20-integration.md)列出五个桌面包的安装测试、七个内核的真实调用、检索样本和 Pocket 正式站验证结果。

历史验收记录包括 [0.2.19 独立桌面包](reports/natsum-0.2.19-desktop.md)、[0.2.18 会员远控](reports/natsum-0.2.18-pocket.md)、[0.2.16 权限与计划](reports/natsum-0.2.16-modes.md)和 [0.2.15 界面与集成](reports/natsum-0.2.15-integration.md)。旧版的安装要求和权限默认值仅适用于对应版本。

- [服务端接口和权限](backend/natsum-service/README.md) · [工作流范围](backend/natsum-workflow/README.md)
- [Gloom 源码](frontend/gloom-app/) · [Dumps 对应源码](frontend/references/dumps/) · [Dumps 接入层](frontend/dumps-host/)
- [发行检查](packaging/audit-release.py) · [运行恢复测试](backend/natsum-service/test_runs.py) · [远控绑定测试](backend/natsum-service/test_remote.py)

Natsum 原创代码采用 [Apache-2.0](LICENSE)，上游组件保留各自许可，见 [NOTICE](NOTICE.md)。
