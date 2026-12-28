# Natsum 桌面更新验收

更新入口沿用 Gloom 的帮助菜单、顶部更新按钮和内嵌更新弹窗。Web、Pocket、源码及窗口验收进程不启用本机更新器。界面显示的是 Natsum 产品版本。

```mermaid
sequenceDiagram
  participant UI as Gloom 菜单与窗口
  participant Main as Electron 主进程
  participant Feed as DeekSuck 与 GitHub
  participant Agent as macOS 定时代理
  UI->>Main: 启动、到期恢复或手动检查
  Main->>Feed: 无凭据只读查询
  Feed-->>Main: 正式版本、目标包、字节数与 SHA-256
  Main-->>UI: 合并请求并广播同一份更新状态
  UI->>Main: 下载、取消、跳过或稍后
  Main-->>UI: 校验通过后可安装并重启或留到正常退出
  Agent->>Feed: 仅开启自动更新且桌面与服务退出
  Agent->>Agent: 对照 GitHub 校验清单、验签和验证内核后再次检查占用并原子交换
```

1. 在当前版本启动后，自动检查只更新菜单与状态。手动检查在原窗口显示结果。多窗口、唤醒和重复点击不新增并发检查，不在工作时弹窗。
2. 隔离 GitHub 限流与镜像故障。任一完整的正式目录均可检测。拒绝错误架构、重复资产、跨仓库 URL、损坏的摘要及预发布版本。服务暂不可用时保留上次已知版本，不能谎报最新。
3. 按 Mac arm64 / x64、Windows x64、Linux x64 deb / 通用包分别匹配唯一安装包。选择通用包的依据为资源目录中的 `portable-linux` 文件。无需系统 Python、Node 或 WSL。
4. 顶部更新按钮打开原生内嵌弹窗。下载时可取消或留在后台，跳过仅影响同一版本的自动提示。开启自动下载后显示进度，关闭则等待主动下载。关闭窗口或点击稍后不退出软件。损坏或不完整的包不能成为可展示的安装包。
5. 0.2.20 起，桌面主进程在交接前复核安装包、任务和其他窗口。忙时等待正常退出。Windows 使用本机安装器，Mac 验签、核对构建号并交换应用，Linux 便携包核对文件清单并原子交换目录。DEB 使用系统安装界面。手动更新和自动安装均不强制中断任务。
6. 本机验收只使用隔离目录。原生发布测试在一次性系统中执行实际安装、升级和卸载，不改开发机的更新任务。

用 `node --test tests/natsum-updates.mjs backend/natsum-electron/renderer-plugin.test.mjs` 验证目录与主进程状态。已有本机 Electron、原生 preload 和前端依赖时，`node tests/natsum-update-electron.cjs` 通过隔离窗口验收原生按钮、对话框、取消重新下载与展示前校验。

正式发布并同步镜像后，运行 `node tests/natsum-updates-live.mjs .release/artifacts 0.2.19 0.2.20`。该命令用新检测器模拟旧版本号，只读取两个正式目录各一次。它会逐项核对本机发布清单、文件大小、镜像地址和版本选择。GitHub 匿名接口限流时单独报告状态，只验证国内目录。旧版 0.2.19 能发现新版，若弹窗仍显示“显示安装包”，需要手动打开已下载的文件完成这次升级。
