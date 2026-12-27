# Natsum

Natsum 是一款本地编程工作台。Gloom 提供聊天、模型选择、思考强度与工作流，Dumps 提供工具时间线、团队协作、文件面板、终端和用量统计。七个内核适配器共用会话、工作区和权限审批。桌面入口免登录。

**[下载桌面安装包](https://github.com/Natsummerance/Natsum/releases/latest)** · [国内下载](https://ai.iphone5.cn/) · [Pocket](https://ai.iphone5.cn/natsum/)

| 平台 | 安装 | 运行环境 |
| --- | --- | --- |
| macOS 13+ · Apple Silicon | 打开 DMG，把 Natsum 拖入「应用程序」 | 原生窗口，自带 Python 和 Node.js。应用采用本地签名，未进行 Apple 公证。 |
| Windows x64 | 运行 Setup.exe，在开始菜单打开 Natsum | 需要已配置的 WSL 2 x64 Linux 发行版和 Python 3.11+。本地服务在 WSL 内运行，界面在 Windows 打开。 |
| Linux amd64 | `sudo apt install ./Natsum-0.2.18-linux-amd64.deb` | Debian / Ubuntu 系列，Python 3.11+。从应用菜单或 `natsum` 启动。 |

使用 0.2.15 或更早版本的 Mac 客户端若找不到新版，请在任务结束并关闭应用后手动安装一次 0.2.18。新版更新器会核对下载摘要、应用签名、版本及内置文件，应用或后台服务运行时推迟替换。

在会话输入框下方选择内核、切换模式并查看 TPS。空闲时可为下一轮选择当前内核支持的模式。例如，DSH 支持标准、PTC、极简和创造模式。计划、团队和会话目标的可用性取决于内核。通过输入框加号或「自动化 → 工作流」打开 Gloom 工作流，运行卡支持查看结果和停止执行。项目文件树从左侧项目目录展开。运行记录使用 Dumps 的会话视图，查看后可返回原草稿。

Pi、ZCode、Codex CLI、DSH、OpenCode 和 Loop 随各平台安装包分发，必要运行依赖、文件搜索工具和 Chisel 一并提供。Claude Code 保留可选适配器。安装包不分发专有 CLI／SDK。用户在桌面端明确选中标有「首次选择时下载」的 Claude Code 后，应用才会从 npm 官方源下载锁定版本到独立目录。账号授权要求见 [NOTICE](../NOTICE.md)。Linux 与 WSL 的 Gloom 终端使用随包的 node-pty。工作流脚本沙箱依赖 macOS 系统接口。

自动路由支持精确模型和编程、办公、文件、计划、目标、工作流等任务规则，可选质量、耗时或 Token 偏好。只在同模型、同任务的有效记录内比较指标。当前随包记录来自 Qwen4 的一次算术短请求，只用于算术任务；编程、办公的初始内核顺序是配置策略。可在内核菜单选择「模型自主选择」，由当前模型发起一次短请求决定本次内核。自有可比较记录可通过 `desktop.json` 的 `routingEvidence` 路径接入，格式见 `backend/natsum-service/routing-evidence.json`。

macOS 原生窗口控制嵌入顶栏。插件设置直接使用 Dumps PluginManagerPage，保留 Gloom 设置导航。团队、模式、权限和计划/目标提示使用 Dumps 原组件。Gloom 原有右栏用于文件、终端等原有面板。

### 本地模型与工作区

推理连接回环地址上的 oMLX/Splash 服务，默认端口为 8000。模型需在服务中加载。Windows / Linux 可在服务所在环境建立回环端口转发。公开分发包含应用，不包含模型、账号、聊天和第三方商业内核。

默认工作区是用户主目录下的 `Natsum Workspace`。Mac 配置位于 `~/Library/Application Support/Natsum/desktop.json`，Linux 及 WSL 位于 `~/.local/share/Natsum/desktop.json`。没有配置文件时使用默认值。设置中的本地服务地址保存后即时生效，已有请求继续使用启动时的连接。可用配置如下。

```json
{
  "workspace": "/path/to/workspace",
  "omlxBaseUrl": "http://127.0.0.1:8000",
  "splashBaseUrl": "",
  "deeksuckBaseUrl": "https://ai.iphone5.cn",
  "omlxSettings": "/path/to/omlx/settings.json"
}
```

oMLX、独立 Splash 使用本机回环地址；独立 Splash 从原生 `/v1/models` 和 `/status` 读取模型、上下文与思考档位，不固定模型 ID。省略独立 Splash 地址时使用 oMLX 管理的 Splash 条目。Deeksuck 默认使用 `https://ai.iphone5.cn`，也可在设置中改用自己的 HTTPS 站点或本机服务。

界面按已适配的内核能力显示控件：Dumps 标准／PTC／极简／创造选择器只在 DSH 下显示；Claude 用户钩子设置只在 Claude 下显示。自动路由只在存在可用候选时提供对应入口。Pi 和 DSH 极简预设不接收原生计划。手动切到不支持计划的内核时，应用会同步退出计划并把当前会话收紧到只读。普通退出恢复先前权限。

参见[七个内核的权限与模式表](../reports/natsum-0.2.16-modes.md#各内核的实际配置)。计划期间项目保持只读。正常退出计划后恢复之前的授权。手动切换到 Pi 或 DSH 极简预设时退出计划并保持只读。

macOS 下，Pi、ZCode、Claude Code、OpenCode 与 Loop 使用进程级写入限制，Codex 和 DSH 采用内核自带的沙盒。内核还可写入必需的私有状态和临时目录。Linux 和 WSL 依赖各内核的原生权限与文件工具检查。完全权限应仅用于信任的项目和插件。

定时和闲时任务沿用同一组模式。向已有会话派发时保留更严格的权限。手机和其他窗口若在选核期间修改权限，本次发送会停止，刷新到新状态后再发。

记忆、技能、命令、定时任务及会话组织复用 Gloom 原服务和仓库，数据保存在 Natsum 自有目录；自动化结果写回共享会话。界面继续使用原组件。原生 CLI 会话恢复、浏览器／电脑控制、云同步及没有宿主实现的插件扩展目前不作为已支持功能展示。

账号、套餐、充值、用量页使用 Deeksuck 原代码；应用用量图复用 Gloom 组件和 ZCode 的原生统计逻辑。默认免登录，本机调用不收费。不将本机 Token 换算成虚构账单。默认连接 https://ai.iphone5.cn，使用本站账号和模型。显式改用自己的回环服务时，可按需启动随包的 Deeksuck / New API，仅在本机监听。选择自建本地账号服务时，首次创建自己的本地管理员后才可登录。账号库保存在 Natsum 自己的数据目录中，关闭应用会退出自己启动的账号服务。套餐与手动充值流程保留原站逻辑，需要配置自己的收款资料，不会凭空产生有效套餐。前端资源与图表均随包，未接入上游云端登录、订阅、CDN 或遥测。外部 MCP、网页搜索和用户自行管理的第三方产品可能需要联网。Claude 适配器不自动安装专有运行时。

可选的 `modelCatalog` 与 `modelPolicy` 接受模型目录与推理策略文件路径。省略模型目录时工作台读取 oMLX 已公布的模型。

### 9B 辅助与 Pi 预算

压缩和自动标题使用同一现有 Qwen3.5 9B 4bit 辅助服务。内核保留自己的压缩切点与 checkpoint；默认摘要输出 32,768 token，2M 是分段处理容量，原生窗口仍为 262,144。9B 按请求加载、结束释放，标题与压缩共享工作槽。本站模型使用当前会员会话访问本站辅助服务；本机模型使用已有本机服务，客户端不下载辅助权重。失败保留原会话和标题，不切回聊天模型；自动标题不覆盖用户改名。

本机模型预算读取 Pi 安全投影，窗口和输出不受后端默认 `max_tokens` 误限。明确硬上限与物理窗口继续生效，Pi 密钥不向页面或源码导出；不修改后端全局设置。详见 `docs/9B辅助与Pi预算.md`。

### 同账号远程与会话恢复

登录 DeekSuck 并在电脑选择本站模型，保持远控开启。内置 Chisel 从电脑主动连接网站，无需公网 IP 或额外开放端口。手机使用同一账号进入 [Pocket](https://ai.iphone5.cn/natsum/)。有多台设备时，从「我的 Natsum」选择电脑。本站管理员 ID 1 的默认入口直连本站主机。网页登出仅关闭当前网页控制。电脑切回本地模型、退出账号或禁用设备时，同账号设备隧道断开。

在同一个系统用户下换绑 DeekSuck 账号时，本机保留工作区和会话历史。**新绑定的账号可以通过 Pocket 操作这份本机工作区，查看已有会话。** 原账号的设备链接和授权立即失效。手机切换账号或设备时，草稿、最近命令和界面状态分开保存。

内核在同一会话中保留原生执行进程；服务端持久化运行和递增事件序号。桌面或手机关闭、刷新后继续订阅已有运行，不重复发起请求。独立 LAN Pocket 仍可按 `backend/natsum-pocket/README.md` 使用设备配对，网站同账号入口无需再配对。

### 源码与构建

- `frontend/gloom-app` 包含主工作台，`frontend/dumps-bridge` 与 `frontend/dumps-host` 负责接入 Dumps 原组件，`frontend/references/dumps` 包含对应客户端源码。
- `backend/` 包含七个适配器、公共权限与 MCP 服务和工作流执行器。Pi 源码随项目提供。ZCode 使用 `docs/upstream-lock.json` 固定的源码修订。
- 使用 Node 24。前端依赖遵循 `frontend/gloom-app/pnpm-lock.yaml`。运行 `python3 packaging/restore-source.py` 拉取 ZCode 指定修订，在 `frontend/gloom-app` 中安装依赖，再于项目根目录运行 `python3 scripts/run_local.py --build --workspace /path/to/workspace`。
- 内置账号运行依赖使用 `packaging/local-services-requirements.txt`。从同版本 Release 下载并解压 `local-services-source.tar.gz`，运行 `python3 packaging/local-services-assets.py --new-api-source /path/to/new-api --platform darwin-arm64` 或 `linux-x64` 构建 New API 并准备对应 Python 依赖。程序会校验实际对应源码清单，保留原 AGPL 许可。
- Pi 原生 CLI 及其完整运行依赖按 `docs/pi-runtime-lock.json` 和 `docs/pi-native-package-lock.json` 固定，`python3 packaging/pi-assets.py` 在项目内按锁恢复且核对关键文件哈希（不执行 npm 安装脚本）；`python3 packaging/file-tools-assets.py` 准备两平台官方 fd，ripgrep 复用对应平台 Codex 的随包文件。工具仅进入 Natsum 私有运行目录，不安装到全局。ZCode 原生发布运行时的来源、SHA-256 与可选插件平台边界见 `docs/zcode-runtime-lock.json`。
- 打包前可运行 `python3 packaging/core.py --check` 与 `python3 packaging/kernel-bundle.py <平台> --check`，只检查输入、不写归档；打包后运行 `python3 packaging/audit-release.py --core --kernel darwin-arm64 --kernel linux-x64` 核对关键入口、资源、校验值和不含运行状态。
- 桌面分发复用构建产物。运行 `python3 packaging/kernel-assets.py` 准备 Linux 原生文件，按 `packaging/kernel-bundle.py` 的输入布局准备两个平台的 DSH 及 macOS 原生文件，为每个平台运行 `python3 packaging/kernel-bundle.py darwin-arm64` 或 `python3 packaging/kernel-bundle.py linux-x64`。运行 `python3 packaging/core.py` 生成公共包，`python3 packaging/release.py icons` 生成图标。macOS 构建机需要 Xcode 命令行工具、ImageMagick、MinGW-w64，以及 `packaging/release.py` 指定的 Node 官方 tar 包、SHA-256 清单与可重定位的 CPython 3.13。运行 `python3 packaging/release.py mac /path/to/portable-python` 与 `python3 packaging/release.py other` 输出三平台安装包。

Natsum 原创代码采用 [Apache-2.0](LICENSE)。上游组件保留各自许可，见 [NOTICE](NOTICE.md)。


## macOS 原桌面入口

新 Mac 包复用原 Electron Main/preload/Window Host、ExtensionSupervisor 与浏览器沙箱，仍只连接 Natsum 同一后端、数据库和原生内核。所有接线源码位于 `backend/natsum-electron`。`scripts/run_local.py --build` 同时重建 Web/Pocket 和原桌面 renderer。

已有构建依赖与平台内核后，运行 `node backend/natsum-electron/build-bootstrap.mjs`、`node backend/natsum-electron/build-renderer.mjs`，将 renderer 输出复制至 `frontend/gloom-app/natsum-web-dist/assets/electron`；再运行 `python3 packaging/core.py --electron` 和 `node packaging/electron-mac.mjs --dmg`。打包器会用 `python3 packaging/core.py --electron --verify` 逐文件核对归档和完整桌面依赖。若先前生成了 Windows 或 Linux 的公共包，请先重新运行 `python3 packaging/core.py --electron`。打包器复用锁定 Electron 44.7.0 ZIP 和既有 portable Node/Python，不自动下载。

macOS 使用 [python-build-standalone](https://github.com/astral-sh/python-build-standalone) 的 Apple Silicon 独立 CPython 3.13。0.2.18 使用 3.13.18，构建号 20261026，签名前 `bin/python3.13` 的 SHA-256 为 `747ca8797fea0949368e9e39d0f75b1eeadbae6c24edadda792ae22299e47a01`。许可证随包保留在 `python/lib/python3.13/LICENSE.txt`。打包只修改暂存副本，让标准库配置跟随应用移动。启动时禁用字节码写入，避免在签名目录内产生缓存。

如果已有经过校验的 Node、npm 和平台内核，可以在独立资源目录准备 `bin/node`、`lib/node_modules/npm`、`LICENSE-Node`、`kernels.tgz` 与 `kernels.sha256`。以下命令会新建 `python` 目录，目标路径必须尚未存在。这里的 `/path/to/standalone` 指包含 `bin/python3.13` 和完整标准库的根目录。打包前和签名后都会检查标准库、动态库、SQLite 和 TLS，拒绝依赖本机 Homebrew 的解释器。

```sh
python3 packaging/portable_python.py --stage /path/to/standalone /path/to/resources/python
node packaging/electron-mac.mjs --portable-resources /path/to/resources --check
node packaging/electron-mac.mjs --portable-resources /path/to/resources --dmg
```

源码运行原桌面入口：使用已按 `docs/electron-runtime-lock.json` 恢复的 Electron 执行 `backend/natsum-electron/bootstrap.mjs`。账号默认连接 DeekSuck；网站配套对接模块的对应源码在 `backend/natsum-deeksuck/website-integration`。Mac 原生电脑控制/PiP、整数据根迁移及远机首次自动安装仍按覆盖清单说明其实际依赖，不使用空成功占位。
