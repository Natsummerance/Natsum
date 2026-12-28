# Windows x64 的 Loop

Windows 包内的 `runtime/deps/loop/loop-x86_64-pc-windows-gnu/loop.exe` 由 [soketlabs/loop v0.7.1](https://github.com/soketlabs/loop/tree/9eb790bdab337c2420172280378364fdb35ded5c) 构建，许可证随包存入 `licenses/loop`。本目录的 `loop-win32.patch` 记录 Natsum 对该版本的改动。用户电脑无需安装 Rust、Python、Git、WSL 或另一个 Loop。

## 构建

以下步骤只给发行维护者使用。在 Natsum 根目录准备 Git、支持安全 tar 解包的 Python 3.12+、Rust 1.89+ 和 MinGW-w64 x64 工具链。跨平台构建在 macOS 或 Linux 使用 `x86_64-w64-mingw32-gcc`、`x86_64-w64-mingw32-ar` 和 `x86_64-w64-mingw32-objdump`，Windows 构建机使用 GNU 工具链与同一架构的 `objdump`。本次构建采用 Rust 1.99.1 和 MinGW-w64 14.0.0。

```sh
git clone --branch v0.7.1 --depth 1 https://github.com/soketlabs/loop.git .release/loop-source
rustup target add x86_64-pc-windows-gnu
python3 packaging/ports/build_loop_win32.py --source .release/loop-source --check
python3 packaging/ports/build_loop_win32.py --source .release/loop-source
```

若已检出 `upstream/loop` 且包含上述提交，可省略克隆和 `--source`。构建脚本从固定提交导出临时源码，核对原版 Cargo.lock 的 SHA-256，应用补丁，执行锁定依赖的 release 构建。补丁仅将已有的 `windows-sys 0.61.2` 加入使用该依赖的工作区包。构建成功且 PE 架构与导入表检查通过后，脚本原子写入 `.release/cache/loop-win32-x64.exe`，供 `packaging/desktop_bundle.py` 使用。可设置 `CARGO_HOME`、`RUSTUP_HOME` 和 `CARGO_TARGET_DIR` 隔离构建目录。锁定依赖已缓存时可设 `CARGO_NET_OFFLINE=true`。

## 适配范围和验收

Windows 代理用 `runtime start --socket -` 通过继承的标准输入输出连接 Loop Wire 原生行协议。会话、权限、工具、子代理、压缩和取消都走原有 Runtime。独立 CLI 的本地连接用仅当前用户可访问的命名管道。文件身份、会话锁、进程存活探测、文档读取器限额和子进程终止改用 Windows 文件句柄、令牌及 Job Object。macOS 和 Linux 继续使用各自发布的原生二进制与 Unix socket。

受限令牌无法打开 Git Bash 的 MSYS 信号管道，工作区和手动审批模式下的命令由 Loop 原生命令工具调用系统 Windows PowerShell，完全访问模式继续使用随包 Git Bash。

在已组装的 Windows 树中使用随包 Python、Git 路径和隔离工作区运行以下测试。测试用本地 HTTP 响应驱动真实内核，检查重复打开会话、工具实际落盘、常驻模式、上下文压缩与取消，不使用用户账号或真实模型。

```sh
python -m unittest test_native_harness.NativeHarness.test_loop test_native_harness.NativeTools.test_loop test_native_harness.NativeActors.test_loop test_native_harness.NativeCompaction.test_loop test_native_harness.NativeCancel.test_loop
```

上述命令在源码 `tests` 目录运行，脚本会定位同级的 `backend` 和 `runtime`。Windows 原生验收须同时记录系统版本及包版本。Wine 可辅助验证 PE 加载、RPC 交互与文件操作，不能替代真实系统验收。
