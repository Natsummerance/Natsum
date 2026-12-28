# Natsum 0.2.19 桌面验收

版本 0.2.19，构建 31。安装入口见 [GitHub Release](https://github.com/Natsummerance/Natsum/releases/tag/v0.2.19) 和 [DeekSuck 概览](https://ai.iphone5.cn/#overview)。具体系统要求见[安装说明](../packaging/README-public.md)。

## 首次启动

- 五个桌面包自带运行环境、搜索工具和 Git。Windows x64 使用每用户原生安装程序，安装前检查文件完整性。无需 WSL、Python 或 Node.js。安装程序不会迁移旧 WSL 里的项目。
- Pi、DSH、Loop、OpenCode、Codex 和 ZCode 随应用提供。Claude Code 的 SDK 由用户首次选择时从官方 npm 下载，自动路由不发起安装。账号、模型权重、第三方项目依赖及外部工具的凭据不进入安装包。
- Windows 随包提供 DSH 文档引擎和帧传输模块使用的六个 x64 运行库。[已固定的微软安装源及文件哈希](../packaging/windows-vc-runtime.json)随源码提供。核对了安装包内 358 个 Windows 二进制文件的导入表，其中 23 个位于共享程序归档。另对比文件引用的 Visual C++ 库和实际提供的函数。未写入系统目录。
- 版本目录在 Windows 上使用短名。启动前仍按完整的程序与内核摘要核对版本。DSH 复用组件自带的临时目录联接，让程序和预览资源都能从较短的路径读取。在深层用户目录验证了 Codex、ripgrep、Loop、OpenCode 和 fd 启动。
- 通过 DSH 的原生转换接口，将中文目录中的一页 DOCX 转换为 PDF，核对后端、页数和文件首尾。实测环境包括已安装的 Apple 芯片版、在 Apple 芯片上运行的 Mac x64 版、无网络的 Ubuntu 24.04 amd64 容器，以及限定使用微软运行库的 Wine 环境。原生操作系统上的安装测试另列于下表。
- 在 [Windows Server 2022 x64 单独安装验收](https://github.com/Natsummerance/Natsum/actions/runs/52235079686)中，打开两个终端、关闭其中一个，在另一个中运行随包 Git 和 Node.js，再输入 `exit`。检查终端、工作区和会话服务都正常退出，项目删除和恢复保留原文件。另核对微软签名，在新目录生成并转换了 DOCX。
- Mac 本地签名、未公证。Windows 安装器无商业证书。Linux 的 Chromium 使用系统支持的沙箱，便携版要有用户命名空间。没有关闭系统安全策略。

## 内核与权限

在一个隔离的本机会话里，使用已加载的 oMLX 模型进行了 28 轮真实工具调用。每种基础权限都经过七个内核，六个支持计划的内核逐一进入计划，最后返回 Pi 验证恢复。以下记录来自本轮 Mac 会话。其他系统会按可用的操作系统沙箱选择执行方式。

| 路由到 | 只读与单次审批 | 工作区内修改 | 完全权限 | 计划 |
| --- | --- | --- | --- | --- |
| Pi | tool_call 拦截 | tool_call 工作区规则 | 开放工具 | 不显示 |
| Claude Code | default + ask | acceptEdits + 工作区限制 | bypassPermissions | plan |
| DSH | workspace-write + tools/pre-execute | workspace-write | danger-full-access | planMode，极简预设除外 |
| Codex | workspace-write + untrusted | workspace-write + on-request | danger-full-access | plan + read-only |
| OpenCode | build + ask | build + 工作区规则 | build + allow | plan + 只读规则 |
| ZCode | build + ask | guarded | yolo | plan |
| Loop | ask | accept-edits | full-access | plan |

新会话默认允许工作区内的修改，保留已有会话的显式设置。只读时读文件和检索直接放行，命令和写入逐次确认。工作区外的文件写入只给一次、一个目标。批准命令不会扩大可写目录。计划保持只读。跨端更改以服务端已提交的版本为准。系统权限和内核的原生限制继续生效。

- 在隔离的工作区中运行 [权限套件](../tests/test_permissions_019.py) 与[重复授权和退出状态测试](../tests/test_permission_replay_019.py)。由固定的模型端请求工具并给出批准或拒绝，实际启动内核、执行命令、核对落盘文件、取消结果和工具状态。用两次相同命令核实没有复用审批。对照退出码 5 和正常输出包含 “Exit code: 5” 的文本。
- 用[桌面端测试](../tests/natsum-mac-product.cjs)在 Apple 芯片 Mac 上跑了七个内核的真实推理与文件读取，检查权限入口、计划、上下文、每条回复的用量、轨迹和统计。任务运行中关闭窗口，重开后继续读取已有任务。另用三份独立桌面配置，让原生扩展在收到创建回执后立即打开会话，再订阅事件、用 Pi 续聊。重复提交创建和输入只产生一份会话和两轮对话。
- 在桌面应用中延后首次运行快照，仍使用本机服务的真实响应。权限返回后、会话尚未恢复时，内核菜单保持禁用。恢复完成后，首次点击能直接切换到 DSH。
- 用原有工作流界面分别选七个内核运行双角色任务，从工作区文件读出 37，计算后保存 42，核对落盘成果与运行记录。取消和超时由[工作流测试](../tests/natsum-workflow-portable.mjs)覆盖，恢复另见[原生命令测试](../tests/test_workflow_native_commands.py)。各内核的专属模式仍由其能力清单控制。

使用[接口清单脚本](../scripts/check-service-bindings.py)对照本机安装版的 `runtime.describe` 与 Electron 目录。62 个服务入口下共有 760 个成员，未分配 0 个。统计包含 34 个已移除的商业接口和 3 个原站 OAuth 跳转接口。此项仅核对调用去向，端到端实测范围见各项记录。

- 用隔离服务、真实 CLI 和本地 HTTP 测试输入复查 [GenUI 跟进、撤销与沙箱释放](../tests/test_native_sandbox_input.py)和[插件会话、资源与中断回放](../tests/test_native_plugin_resources.py)，共 7 项通过。
- [浏览器传输测试](../tests/full-service-proxy-browser.cjs)故意断开处理端，核对 597 个方法与 55 个事件能够返回真实错误。[通信测试](../tests/service-channel-browser.cjs)另验二进制、订阅丢失、重试、溢出与取消等 10 项。

## 界面和插件

[登录弹窗](natsum-0.2.19-login.png) · [添加来源](natsum-0.2.19-plugins.png) · [测试数据与安装包校验值](natsum-0.2.19-evidence.json)

- 桌面与 Pocket 验证了单题、多题、计划审批、失败重试、流中断、回放和跨窗口标题刷新。仅在实际有多个问题时显示分页。断线时保留原卡片和输入，下一项不显示上一项的报错。项目里的会话树保留，最近会话按实际活动排序。用两个目录里的同编号会话校验重命名、归档、取消和删除范围。
- 原生媒体卡片在文件头可用时提前预留位置。测试覆盖慢加载、续租、重复引用、损坏文件和越界链接。桌面与手机的媒体加载前后，按钮位移不超过 1 个 CSS 像素。弹窗与预览沿用 Gloom 和 DSH 的现有组件。见[成果预览规格](../frontend/gloom-app/specs/natsum-deliverables.md)。
- 验收时从 GitHub 读取 [Natsummerance](https://github.com/Natsummerance/skills) 338 项、[OpenAI](https://github.com/openai/skills) 39 项、[Anthropic](https://github.com/anthropics/skills) 19 项、[Vercel](https://github.com/vercel-labs/agent-skills) 9 项，以及 [Superpowers](https://github.com/obra/superpowers-marketplace) 10 项和 [Claude 官方插件市场](https://github.com/anthropics/claude-plugins-official) 316 项。数量会随上游变动。六个来源均从界面进入、检索。用临时配置对个人技能完成安装、切换状态、更新、重开、卸载和移除来源。未默认安装或逐一执行外部仓库中的所有插件。
- 从本机已有的第三方插件副本中校验七个锁定版本。在临时环境逐个安装，检查七个内核的启用、停用和恢复状态。通过本机模型请求 ZCode 的 `Skill` 读取 `frontend-design`。再从自动路由进入团队会话，实际启动 `feature-dev:code-explorer` 子任务并核对文件中的随机值。结束时卸载测试副本并移除临时来源。详见[第三方插件验收](../tests/live_personal_plugins.py)。
- [Pocket 实测](../tests/live-pocket.py)使用隔离站点、临时账号、New API 和 Chisel 隧道。普通会员和管理员在 390 × 844 的 Chromium 手机窗口进入对话。会员端添加、读取并移除项目，确认原目录仍在。切换到 oMLX 后，会员设备授权撤销。管理员端通过 Pi 和已加载的本机模型读取随机测试文件，核对回复落盘和事件。套餐查询与重复订单只访问隔离站点，未真实付款或修改余额。
- 在 DeekSuck 正式站使用管理员账号新建临时会话验证 Pocket。登录前后分别返回登录页和应用页，工作区与已安装的 Mac 版一致，七个内核均就绪。57 组接口与手机端清单一致，macOS 电脑控制权限仅在桌面端管理。注销后复用该会话返回 HTTP 401。
- 账号隔离远程设备和授权，同一系统用户保留本机工作区。此次手机交互使用浏览器模拟视口。[上版正式站的账号验证](natsum-0.2.18-pocket.md)单独记录。

## 安装验证与更新

原生安装测试按发布资产的 SHA-256 取得对应文件，在临时目录启动桌面和原生内核，核对私有运行环境及升级后的本地数据。测试支持的系统与实际执行环境分开列出。Windows 10 用户电脑未参与本轮实验。入口见[手动验证工作流](../.github/workflows/native-release.yml)。

各包均用其自带的 Node.js 运行七项[工作流隔离测试](../tests/natsum-workflow-portable.mjs)，覆盖跨环境请求、取消、超时、资源限制和卡住后的恢复。

各系统只运行适用的原生测试。Windows 专用的命令行参数、OpenCode 格式化和短文件名审批在 Windows 测试，Unix 临时目录规则和长路径套接字在 Mac、Linux 测试。GitHub 技能库联网检查在独立任务中运行。各平台跳过项与原因见[验收数据](natsum-0.2.19-evidence.json)。

| 安装文件 | 验收环境 | 文件大小 | 原生运行记录 |
| --- | --- | ---: | --- |
| Apple 芯片 DMG | 本机 macOS 27.2.1 arm64 | 950.3 MiB | [本机通过](natsum-0.2.19-evidence.json) |
| Intel DMG | macOS 15 x64 | 985.5 MiB | [通过](https://github.com/Natsummerance/Natsum/actions/runs/52236002898) |
| Windows x64 EXE | Windows Server 2022 x64 | 972.9 MiB | [通过](https://github.com/Natsummerance/Natsum/actions/runs/52235037095) |
| Linux x64 DEB | Ubuntu 24.04 | 994.7 MiB | [通过](https://github.com/Natsummerance/Natsum/actions/runs/52236356073) |
| Linux x64 tar.gz | Ubuntu 22.04 | 994.7 MiB | [通过](https://github.com/Natsummerance/Natsum/actions/runs/52234901619) |

每份包都用实际桌面窗口检查七个内核的切换、权限和计划入口。Claude Code 的首次选择走随包 npm。命令测试由固定输入触发，使用真实进程和文件。Windows 另验从旧版标记升级、卸载后保留配置、六个运行库的微软签名、原生帧传输模块加载，以及 DOCX 到 PDF 的实际转换。

Apple 芯片的两次 GitHub 任务均未分配到机器。该行采用本机全新安装的实测数据，详见验收数据中的 `local_dmg_install`。其余四份包的链接指向已完成的 GitHub Actions 运行。

Ubuntu 22.04 初次测试中，ZCode 初始化超过了 20 秒的测试时限。之后两次从同一份便携包全新安装（[第二次记录](https://github.com/Natsummerance/Natsum/actions/runs/52234948878)），逐次检查启动阶段和命令执行，均正常完成。Intel Mac 冷启动的首次服务查询单独计时。测试时限仅影响验收脚本，产品中的命令和审批逻辑保持原样。

在本机 macOS 27.2.1 上另从 Apple 芯片 DMG 全新复制应用，核对签名与已安装版的核心归档、内核归档、启动脚本。使用空白目录运行后端和独立桌面，首次选择 Claude Code 由随包 npm 下载锁定的 SDK。七个内核均切换成功，41 项适用的 Python 测试及 7 项工作流测试通过。临时应用和临时用户目录已清理。

切换到本机 0.2.19 前确认没有活动任务，安装后重新启动。应用签名、内部版本、核心归档哈希和七个内核的就绪状态均通过检查。Gloom 类型和架构检查通过，静态检查有 508 条警告、0 个错误。

在临时目录用五个候选包演练 DeekSuck 下载。逐个比对文件头、中间和末尾的分段响应。使用正式站下载模块加载这份候选清单，在 320、390、768、1024 和 1280 像素宽度下展开每个校验值，检查镜像、GitHub 地址和卡片布局。

桌面按操作系统、架构和安装格式查找稳定版。测试覆盖无更新、更新版本、重复检查、网络故障、错误哈希、目标不匹配与回滚。0.2.18 的 Windows 和 Linux 用户需手动安装一次新版。Mac 的旧版检测若受 GitHub 限流，可从镜像安装对应架构的 DMG。

## 适配依据

[Codex App Server](https://developers.openai.com/codex/app-server) 与 [Codex Windows](https://developers.openai.com/codex/windows) 用于核对会话、审批和 Windows 隔离边界。[Claude Code 权限](https://code.claude.com/docs/en/permissions) 和 [OpenCode 权限](https://opencode.ai/docs/permissions/) 用于核对各自原生模式。本机权限行为以锁定版本的实际测试为准。
