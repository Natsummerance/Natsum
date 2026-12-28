# Natsum

Natsum 原创代码采用 [Apache-2.0](LICENSE)。下列组件保留各自的许可证、版权声明及适用条款。0.2.20 的 macOS、Windows 和 Linux 桌面包共用前端与适配层，按平台选用原生依赖。

## 界面与内核

- Gloom 的 [Apache 许可证](frontend/gloom-app/LICENSE)、[NOTICE](frontend/gloom-app/NOTICE.md) 与[第三方声明](frontend/gloom-app/THIRD-PARTY-NOTICES.md)随源代码保留。Dumps 客户端采用 [MIT](frontend/dumps-host/public/LICENSE-Dumps.txt)。
- 桌面包内置 Pi（MIT）、ZCode（Apache-2.0）、Codex CLI（Apache-2.0）、DSH（MIT）、OpenCode（MIT）和 Loop（Apache-2.0）。参见[上游修订](docs/upstream-lock.json)、[Pi 运行依赖](docs/pi-runtime-lock.json)、[ZCode 发布文件](docs/zcode-runtime-lock.json)和 [Windows Loop 补丁与构建说明](packaging/ports/loop-win32.md)。各适配器、插件和上游发布文件的许可分别保留。Cordis 编写指南改编自 DSH 的 MIT 许可教程。
- Claude Code 适配器是可选组件。安装包不包含 Claude Code 或其专有 Agent SDK。在桌面端明确选择标有「首次选择时下载」的选项后，应用才会从 npm 官方源获取[锁定的 SDK](backend/natsum-claude/runtime/package-lock.json)。自动路由和 Pocket 不触发安装。使用者须遵守 [Anthropic 的条款与认证要求](https://code.claude.com/docs/en/legal-and-compliance)。适配器和 DeekSuck 账号均不授予第三方产品使用权或再分发权。

## 运行环境与工具

- 四套桌面运行环境均包含 Electron、Node.js、npm、CPython 3.13 及相应许可材料。原生组件、工具及分发文件的版本、来源和摘要见[桌面依赖锁](docs/desktop-assets-lock.json)。Node.js 许可位于 `LICENSE-Node`，Python 与 JavaScript 依赖保留各自的许可。随包 certifi 根证书集采用 MPL-2.0。
- Windows 的 DSH 文档预览使用 [LibreOfficeKit 0.2.4](https://github.com/deepseek-ai/dsh-libreoffice-kit)（MPL-2.0）。[上游包](https://registry.npmjs.org/@deepseek-ai/libreoffice-kit/-/libreoffice-kit-0.2.4.tgz)和[构建补丁](packaging/windows_office.py)可还原随附的 JavaScript 源文件。补丁让程序和资源共用组件自带的短路径。Microsoft Visual C++ 运行库的[版本与校验值](packaging/windows-vc-runtime.json)和[分发说明](packaging/windows-vc-runtime.txt)随包提供。
- Git 与 dugite-native 保留 GNU GPL v2 许可文本。Git LFS、Git Credential Manager 和 Git 发行包中的其他工具各自保留许可。详见[对应版本源码与许可](packaging/licenses/README.md)。Windows 包将随 Git 分发的 GNU Bash 同时提供为 `sh.exe` 和 `bash.exe`。
- Chisel（MIT）用于已授权的远程设备连接。fd（MIT 或 Apache-2.0）与 Codex 发行包中的 ripgrep 用于文件和文本搜索。这些工具由应用私有目录提供。

## 本机检索

- 简繁检索表取自 Unicode 17.0 的 kSimplifiedVariant，附带[数据来源与许可说明](docs/本机知识库与检索.md)。
- [洋葱站点目录](backend/natsum-service/knowledge/onion-directory.json)摘编自 Alec Muffett 的 [Real-World Onion Sites](https://github.com/alecmuffett/real-world-onion-sites/blob/59b61ac89aa1d3dea333b992341817a37fb5f180/README.md)，保留原作的 CC BY-SA 许可。仅选取站名、分类和网址，去重后合并 [Tor Project 公开地址](https://onion.torproject.org/)。改编后的目录按相同许可提供，生成器见 [onion_directory.py](packaging/onion_directory.py)。
- [Multilingual E5 Small](https://huggingface.co/intfloat/multilingual-e5-small) 与 [Tor Expert Bundle](https://www.torproject.org/download/tor/) 由用户按需安装，遵循各组件的许可。桌面安装包不含模型权重、Tor 程序或预装浏览器扩展。

## 本地服务与网站

账号、充值与用量页面复用项目所有者提供的 DeekSuck 服务。修改后的 New API 作为独立回环进程运行，保留 [AGPL-3.0 许可](backend/natsum-deeksuck/NEW-API-LICENSE)和[附加声明](backend/natsum-deeksuck/NEW-API-NOTICE)。同版本 Release 的 `Natsum-0.2.20-local-services-source.tar.gz` 提供对应源码，文件摘要见 [new-api-source.json](backend/natsum-deeksuck/new-api-source.json)。应用用量查询和统计生成器复用保留许可的 ZCode 源码。

本地服务保留 Gloom 的记忆、技能、命令、钩子、自动化和任务组织实现。自定义命令展开代码从 Gloom 的 `apps/gloom-cli/packages/contracts/src/commands/index.ts` 复制到 `backend/natsum-core/vendor/gloom-custom-commands.ts`，沿用 Gloom 的许可和上游声明。
