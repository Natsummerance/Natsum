# Natsum

Natsum 是一款本地编程工作台。Gloom 提供聊天、模型选择、思考强度与工作流，Dumps 提供工具时间线、团队协作、文件面板、终端和用量统计。七个内核适配器共用会话、工作区和权限审批。桌面入口免登录。

**[下载桌面安装包](https://github.com/Natsummerance/Natsum/releases/latest)**

| 平台 | 安装 | 运行环境 |
| --- | --- | --- |
| macOS 13+ · Apple Silicon | 打开 DMG，把 Natsum 拖入「应用程序」 | 原生窗口，自带 Python 和 Node.js。应用采用本地签名，未进行 Apple 公证。 |
| Windows x64 | 运行 Setup.exe，在开始菜单打开 Natsum | 需要已配置的 WSL 2 x64 Linux 发行版和 Python 3.11+。本地服务在 WSL 内运行，界面在 Windows 打开。 |
| Linux amd64 | `sudo apt install ./Natsum-0.1.0-linux-amd64.deb` | Debian / Ubuntu 系列，Python 3.11+。从应用菜单或 `natsum` 启动。 |

输入框下方可查看 TPS 和用量。聊天区右上角可打开工作流、团队协作、工具记录与文件。桌面包包含 Natsum 直连、Pi、ZCode 的运行模块与七个适配器。Codex CLI、Claude Agent SDK、DSH、OpenCode 和 Loop 使用各自独立的执行器安装。交互终端与工作流脚本沙箱当前使用 macOS 系统接口。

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

可选的 `modelCatalog` 与 `modelPolicy` 接受模型目录与推理策略文件路径。省略模型目录时工作台读取 oMLX 已公布的模型。`kernelSource` 可指向已经安装项目依赖的独立 Natsum 源码目录，桌面版会复用其中的可选执行器。

### 源码与构建

- `frontend/gloom-app` 包含主工作台，`frontend/dumps-bridge` 与 `frontend/dumps-host` 负责接入 Dumps 原组件，`frontend/references/dumps` 包含对应客户端源码。
- `backend/` 包含七个适配器、公共权限与 MCP 服务和工作流执行器。Pi 源码随项目提供。ZCode 使用 `docs/upstream-lock.json` 固定的源码修订。
- 使用 Node 24。前端依赖遵循 `frontend/gloom-app/pnpm-lock.yaml`。运行 `python3 packaging/restore-source.py` 拉取 ZCode 指定修订，在 `frontend/gloom-app` 中安装依赖，再于项目根目录运行 `python3 scripts/run_local.py --build --workspace /path/to/workspace`。
- 桌面分发复用构建产物。运行 `python3 packaging/core.py` 生成公共包，`python3 packaging/release.py icons` 生成图标。macOS 构建机需要 Xcode 命令行工具、ImageMagick、MinGW-w64，以及 `packaging/release.py` 指定的 Node 官方 tar 包、SHA-256 清单与可重定位的 CPython 3.13。运行 `python3 packaging/release.py mac /path/to/portable-python` 与 `python3 packaging/release.py other` 输出三平台安装包。

Natsum 原创代码采用 [Apache-2.0](LICENSE)。上游组件保留各自许可，见 [NOTICE](NOTICE.md)。
