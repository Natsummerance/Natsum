# Natsum

Natsum 是一款本地编程工作台。Gloom 提供聊天、模型选择、思考强度与工作流，Dumps 提供工具时间线、团队协作、文件面板、终端和用量统计。七个内核适配器共用会话、工作区和权限审批。桌面入口免登录。

**[下载桌面安装包](https://github.com/Natsummerance/Natsum/releases/latest)**

| 平台 | 安装 | 运行环境 |
| --- | --- | --- |
| macOS 13+ · Apple Silicon | 打开 DMG，把 Natsum 拖入「应用程序」 | 原生窗口，自带 Python 和 Node.js。应用采用本地签名，未进行 Apple 公证。 |
| Windows x64 | 运行 Setup.exe，在开始菜单打开 Natsum | 需要已配置的 WSL 2 x64 Linux 发行版和 Python 3.11+。本地服务在 WSL 内运行，界面在 Windows 打开。 |
| Linux amd64 | `sudo apt install ./Natsum-0.1.2-linux-amd64.deb` | Debian / Ubuntu 系列，Python 3.11+。从应用菜单或 `natsum` 启动。 |

在会话输入框下方选择内核、切换模式并查看 TPS。模式菜单包含团队协作、会话目标、计划、工作流与运行记录。项目文件树从左侧项目目录展开。运行记录使用 Dumps 的会话视图，查看后可返回原草稿。

Pi、ZCode、Codex CLI、DSH、OpenCode 和 Loop 随各平台安装包分发。首次选用 Claude Code 时，Natsum 用随包 Node 和 npm 从官方 npm 注册表下载锁定的 Claude Agent SDK，校验完整性并安装到用户数据目录内的 `kernels/`。自动路由命中 Claude 同样会准备内核。下载失败可重新选择。交互终端与工作流脚本沙箱当前使用 macOS 系统接口。

自动路由支持精确模型和编程、办公、文件、计划、目标、工作流等任务规则，可选质量、耗时或 Token 偏好。只在同模型、同任务的有效记录内比较指标。当前随包记录来自 Qwen4 的一次算术短请求，只用于算术任务；编程、办公的初始内核顺序是配置策略。可在内核菜单选择「模型自主选择」，由当前模型发起一次短请求决定本次内核。自有可比较记录可通过 `desktop.json` 的 `routingEvidence` 路径接入，格式见 `backend/natsum-service/routing-evidence.json`。

macOS 原生窗口控制嵌入顶栏。插件设置直接使用 Dumps PluginManagerPage，保留 Gloom 设置导航。团队、模式、权限和计划/目标提示使用 Dumps 原组件。Gloom 原有右栏用于文件、终端等原有面板。

### 本地模型与工作区

推理连接回环地址上的 oMLX/Splash 服务，默认端口为 8000。模型需在服务中加载。Windows / Linux 可在服务所在环境建立回环端口转发。公开分发包含应用，不包含模型、账号、聊天和第三方商业内核。

默认工作区是用户主目录下的 `Natsum Workspace`。Mac 配置位于 `~/Library/Application Support/Natsum/desktop.json`，Linux 及 WSL 位于 `~/.local/share/Natsum/desktop.json`。没有配置文件时使用默认值，修改后重启服务。可用配置如下。

```json
{
  "workspace": "/path/to/workspace",
  "omlxPort": 8000,
  "omlxSettings": "/path/to/omlx/settings.json"
}
```

可选的 `modelCatalog` 与 `modelPolicy` 接受模型目录与推理策略文件路径。省略模型目录时工作台读取 oMLX 已公布的模型。

### 源码与构建

- `frontend/gloom-app` 包含主工作台，`frontend/dumps-bridge` 与 `frontend/dumps-host` 负责接入 Dumps 原组件，`frontend/references/dumps` 包含对应客户端源码。
- `backend/` 包含七个适配器、公共权限与 MCP 服务和工作流执行器。Pi 源码随项目提供。ZCode 使用 `docs/upstream-lock.json` 固定的源码修订。
- 使用 Node 24。前端依赖遵循 `frontend/gloom-app/pnpm-lock.yaml`。运行 `python3 packaging/restore-source.py` 拉取 ZCode 指定修订，在 `frontend/gloom-app` 中安装依赖，再于项目根目录运行 `python3 scripts/run_local.py --build --workspace /path/to/workspace`。
- 桌面分发复用构建产物。运行 `python3 packaging/kernel-assets.py` 准备 Linux 原生文件，按 `packaging/kernel-bundle.py` 的输入布局准备两个平台的 DSH 及 macOS 原生文件，为每个平台运行 `python3 packaging/kernel-bundle.py darwin-arm64` 或 `python3 packaging/kernel-bundle.py linux-x64`。运行 `python3 packaging/core.py` 生成公共包，`python3 packaging/release.py icons` 生成图标。macOS 构建机需要 Xcode 命令行工具、ImageMagick、MinGW-w64，以及 `packaging/release.py` 指定的 Node 官方 tar 包、SHA-256 清单与可重定位的 CPython 3.13。运行 `python3 packaging/release.py mac /path/to/portable-python` 与 `python3 packaging/release.py other` 输出三平台安装包。

Natsum 原创代码采用 [Apache-2.0](LICENSE)。上游组件保留各自许可，见 [NOTICE](NOTICE.md)。
