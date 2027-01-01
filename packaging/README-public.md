# Natsum 0.2.22 桌面版

[GitHub 正式版与 SHA256SUMS.txt](https://github.com/Natsummerance/Natsum/releases/latest) · [DeekSuck 概览国内下载](https://ai.iphone5.cn/#overview) · [Pocket](https://ai.iphone5.cn/natsum/) · [本机知识库与检索](../docs/本机知识库与检索.md)

## 选择安装包

各版本自带 Electron、Python 3.13、Node.js、npm、Git、文件搜索工具和 Chisel。使用桌面版无需安装这些开发工具。Windows 安装包同时提供 DSH 文档转换和预览所需的 Visual C++ 运行库，限应用内使用，不修改系统目录。运行项目自身的构建脚本、外部 MCP 或本机模型服务时，仍需满足相应项目的依赖。

| 系统 | 文件 | 安装和启动 |
| --- | --- | --- |
| macOS 13.5+，Apple 芯片 | `Natsum-0.2.22-macOS-arm64.dmg` | 打开磁盘映像，将 Natsum 拖到「应用程序」，从该目录启动。 |
| macOS 13.5+，Intel | `Natsum-0.2.22-macOS-x64.dmg` | 同上。可在「关于本机」中查看芯片或处理器。 |
| Windows 10 及以上，x64 | `Natsum-0.2.22-Windows-x64-Setup.exe` | 双击安装。优先选择空间充足、可写的非系统 NTFS 盘，安装时可以改目录。安装结束后自动打开，也可从开始菜单启动。无需 WSL。 |
| Linux x86_64，Debian 12、Ubuntu 22.04 及后续兼容版本 | `Natsum-0.2.22-linux-amd64.deb` | 在下载目录运行 `sudo apt install ./Natsum-0.2.22-linux-amd64.deb`，从应用菜单或 `natsum` 启动。 |
| 其他兼容 Linux x86_64 桌面环境 | `Natsum-0.2.22-linux-amd64.tar.gz` | 解压到用户可写目录，保留可执行权限，运行 `./Natsum/natsum`。 |

Linux 需要 glibc 2.35+、libstdc++、GTK 3、libcurl4、NSS、图形与音频等桌面运行库。`.deb` 的依赖列表见 [release.py](release.py)。通用包还需要系统允许普通用户创建用户命名空间。系统限制该能力时，请优先使用适配发行版的 `.deb`，保留 Chromium 沙箱。

## 首次启动

1. Windows 安装程序会校验并展开运行时。其他平台首次打开新版本时完成这一步。首次准备可能比后续启动久。
2. 选择项目目录。默认工作区是主目录下的 `Natsum Workspace`。输入框下方可以选择模型、内核和权限。
3. 使用本站模型时，登录 DeekSuck，选择当前账号有权使用的模型。已有本机模型服务时可免登录使用。安装包不含模型权重和账号数据。

Pi、ZCode、Codex CLI、DSH、OpenCode 和 Loop 随包提供。Claude Code 是可选项。首次在桌面端明确选择「首次选择时下载」的 Claude Code 才会从 `registry.npmjs.org` 下载固定版本的 `@anthropic-ai/claude-agent-sdk`，当前为 `0.3.337`。平台包分段续传并核对 SHA-512，随包 npm 按原锁文件安装。网络不支持分段时由 npm 直接获取。依赖保存在应用的 `kernels` 目录。自动路由和 Pocket 只调用已经就绪的内核。第三方账号与授权要求见 [NOTICE](../NOTICE.md)。

### 电脑和浏览器

- 在 Mac 或 Windows 上打开「设置 → 电脑控制」。Mac 按系统提示授予辅助功能权限，需要截图时再授权屏幕录制。手机端无法代开本机权限。
- 启用「浏览器控制」即可使用内置浏览器，无需安装扩展。访问需要登录的站点时，先在内置浏览器里登录，再到「知识库 → 网页」填入链接，点击底部的地球图标「用已登录的浏览器导入」。只导入页面可见的正文。

## 本机知识库

用「＋ → 知识库」导入文件，或明确要求模型按题材和范围跨站建库。普通搜索不会建库。新库默认只在当轮启用。选择资料、章节范围后点「用于对话」。从检索框右侧选「文风」可对照草稿，选「拓展」可对照证据并继续检索。详见[本机知识库与检索](../docs/本机知识库与检索.md)。

## 版本更新与签名

0.2.22 会在启动后和运行期间自动检查稳定版。唤醒或切回窗口时，仅在到期后补查。也可从应用菜单或「帮助」选择「检查更新」。检测使用 [DeekSuck 发布目录](https://ai.iphone5.cn/api/natsum/downloads) 与 [GitHub Releases](https://github.com/Natsummerance/Natsum/releases)，按平台、处理器和安装包类型选择文件。

- 开启「自动更新」后，客户端在后台下载并核对文件大小和 SHA-256。在 Windows、安装到「应用程序」的 Mac、Linux 通用包上，正常退出且本机任务结束后交给安装程序。也可单击「安装更新」。Linux DEB 使用系统安装程序，可能需要授权。
- 0.2.19 可检测本版。如果旧界面显示「显示安装包」，需打开该文件进行本次升级。
- 安装在 `/Applications/Natsum.app` 的 Mac 客户端开启上述选项后，也可在应用和服务完全退出时由后台代理更新。代理另行核对官方清单、应用签名、版本、构建号和内置归档。运行中的任务不会因更新而被强制重启。
- 手动安装前可将下载文件的 SHA-256 与同版 `SHA256SUMS.txt` 对照。Mac 采用本地临时签名（ad hoc），未获 Apple 公证。Windows 安装包未使用商业代码签名证书。系统可能提示无法验证发布者。

**从 0.2.18 升级**时，Windows 和 Linux 用户需手动安装一次新版。Windows 旧版 WSL 数据留在原发行版的用户目录，不会自动迁入 Windows。本次安装无需卸载 WSL。旧版 Mac 更新代理仅支持 Apple 芯片并依赖 GitHub，检测失败时请手动下载。旧版验证记录见 [0.2.18 会员远控](../reports/natsum-0.2.18-pocket.md)。

## 权限与计划

首次使用的新会话默认「工作区内修改」。显式选择过的默认权限和已有会话的授权会保留。自动路由按当前会话权限、预设和本轮所需能力筛选内核。

| 模式 | 实际行为 |
| --- | --- |
| 工作区内修改 `workspace-write` | 自动允许工作区内的文件操作和受限命令。写入工作区外的文件须单独确认，一次批准只对应本次操作的一个目标，不会授权整个目录。 |
| 只读，手动审批 `read-only` | 读取和搜索可直接执行。文件修改和命令逐项询问。拒绝后不执行该项，批准命令不扩大可写范围。 |
| 完全权限 `danger-full-access` | 不再由 Natsum 逐项审批，也不限制在当前工作区内写入。系统权限和内核自身限制仍生效。仅对可信项目和插件使用。 |
| 计划模式 `/plan` | 计划期间项目始终只读，即使进入前是完全权限。正常退出后恢复原权限。手动切至 Pi 或 DSH 极简预设时会退出计划并保持只读。 |

越界写入须经过支持单文件授权的入口。越界命令、受保护目录以及不能确认目标的链接不会因此获准。内核可以使用必要的私有状态和临时目录。受限模式依赖内核沙箱或平台隔离机制，无法隔离命令时仅提供受控的文件、搜索等工具。手动审批不适用于计划和只读子任务。

界面按内核显示原生选项。例如，DSH 的标准、PTC、极简和创造预设仅在 DSH 中出现。`/goal`、团队、工作流和插件能力取决于当前内核、预设和宿主环境。动态工作流保留 Gloom 的运行记录和恢复逻辑。macOS 使用系统沙盒，Windows 和 Linux 使用随包的 QuickJS WebAssembly 隔离脚本。手动运行时可以直接读取项目文件。只读模式执行已声明命令前会单独确认。定时和闲时任务派发到已有会话时保留较严格的权限。其他窗口或手机在选核期间更改授权时，请核对最新状态后再发送。

## 数据、模型与远控

桌面服务默认监听本机 `127.0.0.1:5279`。配置文件 `desktop.json` 和启动日志 `desktop.log` 位于应用数据目录。

| 系统 | 数据目录 |
| --- | --- |
| macOS | `~/Library/Application Support/Natsum/` |
| Windows | 新装通常为所选盘下的 `Natsum\Runtime`。升级沿用原位置，目录索引在 `%LOCALAPPDATA%\Natsum.Desktop`。 |
| Linux | `$XDG_DATA_HOME/Natsum/`，默认 `~/.local/share/Natsum/` |

会话、内核状态和知识库由本机的 `.natsum` 管理。Windows 的「常规」可分别选择应用、会话与知识库、插件的位置。修改后重启生效。关闭中的任务会延后迁移。

在「模型设置」可以添加个人 API、编辑模型并试连。在设置中可以修改本机服务地址。oMLX 默认使用 `http://127.0.0.1:8000`，模型需在服务中加载。独立 Splash 通过 `/v1/models` 和 `/status` 提供可用模型信息。未指定独立地址时，使用 oMLX 管理的 Splash 条目。Windows 或 Linux 上也可使用映射到本机回环端口的兼容服务。

DeekSuck 默认连接 `https://ai.iphone5.cn`。套餐、充值和用量取自当前站点的账号服务。本机模型的用量单独统计。可在设置中指定自己的 HTTPS 站点或回环服务。明确选择自建本机账号服务时，应用可按需启动随包的 DeekSuck 与 New API，首次使用需自行创建本地管理员。

压缩和自动标题共用 9B 辅助服务。本站模型使用同一会员会话访问本站辅助服务，本机模型依赖已有的本机辅助服务。辅助失败时保留原记录。内核自行决定压缩切点。模型预算与思考档位参考 Pi 的安全投影，详见 [9B 辅助与 Pi 预算](../docs/9B辅助与Pi预算.md)。

登录后选择本站模型并启用远控，电脑使用随包运行时建立同账号加密连接。旧站点兼容通道仍可协商使用 Chisel。手机用同一账号打开 [Pocket](https://ai.iphone5.cn/natsum/)，多台电脑从「我的 Natsum」选择。本站管理员 ID 1 默认直连站点主机。断网或刷新后重新连接会同步任务进度、权限和计划状态。请保持电脑及服务在线。

电脑切换到本机模型、退出账号或禁用远控会断开对应的设备隧道。远程设备按账号隔离。**同一系统用户的本机工作区和历史会话在换绑后保留，新绑定的账号可从 Pocket 访问这些数据。** 独立直连入口使用 [DSH Pocket 网关](../backend/natsum-pocket/README.md)的设备配对。

## 源码与构建

[网站对接目录](../backend/natsum-deeksuck/website-integration/README.md)包含 Natsum 的下载、登录和设备接入模块。独立 DSH 的压缩传输、网站其他上传路由和全站样式由站点自行维护。合并时请保留原网关的其他处理逻辑。

以下步骤只供开发和发行维护者使用。在干净的项目根目录操作，避免重建已有的依赖目录。Web 开发入口见[从源码启动](../README.md#从源码启动)。

本版构建流程以 Apple 芯片 Mac 为例，使用 Node.js 24、npm、pnpm 10.33.2、Python 3.13 与 pip、Git、curl、Go、Xcode 命令行工具和 ImageMagick。Windows 交叉打包还使用 7-Zip、隔离的 Wine 启动器、Rust 和 MinGW-w64。校验 Intel Mac 运行时需能执行 x86_64 程序。目标电脑无需这些构建工具。

### 恢复源码和公共依赖

```sh
python3 packaging/restore-source.py
(cd frontend/gloom-app && pnpm install --frozen-lockfile)
npm ci --prefix backend/natsum-tools --ignore-scripts --no-audit --no-fund
python3 packaging/pi-assets.py
python3 packaging/chisel-assets.py
mkdir -p runtime/deps/dsh
cp backend/natsum-dsh/package.json backend/natsum-dsh/package-lock.json runtime/deps/dsh/
npm ci --prefix runtime/deps/dsh --include=optional --ignore-scripts --no-audit --no-fund
```

- `restore-source.py` 只恢复固定修订的 ZCode 源码。另按 [upstream-lock.json](../docs/upstream-lock.json) 准备 `upstream/codex`、`upstream/dsh`、`upstream/opencode` 和 `upstream/loop`，打包时需读取各目录中的 `LICENSE`。
- ZCode 的发布运行时单独放在 `runtime/deps/zcode/`。使用 [ZCode 文件锁](../docs/zcode-runtime-lock.json) 标明的官方应用 `Contents/Resources/glm` 及对应来源记录，包含 `zcode.cjs`、`provider`、`packages`、`LICENSE` 和 `SOURCE.json`。打包器校验入口和供应商文件，再按目标架构替换 sharp、libvips 及 koffi 依赖。原始来源记录中的 `darwin-arm64` 只指输入包。
- 从同版 Release 获取 `Natsum-0.2.22-local-services-source.tar.gz` 并解压。下面的 `NEW_API` 要指向和 [new-api-source.json](../backend/natsum-deeksuck/new-api-source.json) 文件清单匹配的源码根目录。
- Windows 构建使用微软 Visual Studio 2022 的 x64 桌面 CRT。来源和文件哈希见[运行库清单](windows-vc-runtime.json)。打包者须具备对应许可，并遵守[微软再分发条款](https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution)。安装包保留[组件声明](windows-vc-runtime.txt)。不需要用户另行运行系统安装程序。
- Windows 版 Loop 由固定提交及补丁交叉编译。先按 [Loop Windows 构建说明](ports/loop-win32.md)准备工具链与源码，运行 `python3 packaging/ports/build_loop_win32.py --source upstream/loop` 生成 `.release/cache/loop-win32-x64.exe`。

### 准备运行时并构建桌面包

```sh
NEW_API=/path/to/new-api
python3 packaging/desktop_assets.py --fetch darwin-arm64 darwin-x64 win32-x64 linux-x64
python3 packaging/local-services-assets.py --new-api-source "$NEW_API" --platform darwin-arm64
for target in darwin-x64 win32-x64 linux-x64
do
  python3 packaging/local-services-assets.py --new-api-source "$NEW_API" --platform "$target" --go-only
done
python3 -c 'from scripts.run_local import build; build()'
python3 packaging/core.py --electron
python3 packaging/core.py --electron --verify
for target in darwin-arm64 darwin-x64 win32-x64 linux-x64
do
  python3 packaging/kernel-bundle.py "$target" --check
  python3 packaging/desktop_bundle.py "$target"
done
python3 packaging/audit-release.py --core --kernel darwin-arm64 --kernel darwin-x64 --kernel win32-x64 --kernel linux-x64
python3 packaging/release.py icons
python3 packaging/release.py mac mac-intel
python3 packaging/release.py windows --wine /path/to/isolated-wine-launcher
python3 packaging/release.py linux
```

`desktop_assets.py` 从[锁定来源](../docs/desktop-assets-lock.json)获取各平台的运行环境和原生依赖，省略 `--fetch` 时只检查缓存。公共账号依赖来自 `runtime/py-services/darwin-arm64-cp313/`，各平台单独装入匹配的二进制扩展。每个 `.release/desktop/<target>` 必须是尚不存在的新目录。`build()` 会构建 Web、Pocket、适配器及原生 Electron 窗口，不启动客户端。

仅复用已验收的整套运行环境时，可在 `audit-release.py` 增加 `--locked-runtime`。该路径核对[发布来源与完整目录摘要](../docs/desktop-runtimes-lock.json)，要求原生依赖清单、内核归档每个字节、Python、Node、工具及许可证均与已发布包一致。内核或依赖有变动时使用上面的上游缓存审核流程。

`release.py linux` 生成 DEB 和通用包，也可用 `deb` 或 `portable` 单独生成。Windows 交叉构建的 `--wine` 参数仅用于发行机上的 PE 资源编辑器。成品位于 `.release/artifacts/`。发布前需生成同版 `SHA256SUMS.txt`，同时提供对应源码、许可与声明。正式发布并同步国内渠道后可按[更新验收说明](../tests/natsum-updates.md)核对目录。许可和来源见 [NOTICE](../NOTICE.md)。
