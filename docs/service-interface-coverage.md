# Natsum 原服务接口覆盖快照

0.2.19 的[路由检查](../scripts/check-service-bindings.py)对照 Electron 服务目录和本机安装版返回的 `runtime.describe`。原有 62 组、757 个成员，加上两条沙箱跟进输入和一条释放接口，共 760 个成员，未分配 0 个。清单包含 34 个已移除的商业接口和 3 个不使用原站 OAuth 跳转的接口。各类数量与实测范围见[桌面验收记录](../reports/natsum-0.2.19-desktop.md)。

复查时可将 `tests/natsum-mac-product.cjs` 在独立配置下生成的 `description.json` 交给路由检查脚本。下方历史清单只涵盖原始接口。路由检查能定位缺少的连接，具体行为仍需在对应的宿主和内核中验证。

## 2026 年 12 月 9 日历史清单

以下记录描述当时的源码。共有62个原Accessor槽、757个成员（689方法、65事件、3聚合属性）。**前端传输已覆盖，后端业务仍未完整。** 机器清单见[service-interface-coverage.json](service-interface-coverage.json)，缺口见[service-interface-remaining.json](service-interface-remaining.json)。

这次仅更新源码与隔离临时目录的runtime description，未加载模型、未读私人聊天、未重跑全部验收。当前53个原Node owner共481个声明成员；这些数量包含内部服务、兼容alias，不是757成员的完成率。Native按executor分别记录，ZCode原协议声明不能外推其他6核。

## 当时可追溯链路

原Project/Terminal/Git/FileWatcher/ManagedWorktree/Inventory与额外本地factory已按真实owner装配，原Controller/Session/Provider有同一实例端口与事件。SourceServer9+24接口和Directory三对象聚合已接原factory，Source HTTP/WS规范身份映射、原Supervisor复用现owner/默认启动现Natsum启动器两条隔离实际链路通过；不是远程机器或全功能验收。

## 当时的缺口

| 组 | 原成员 | 当前边界 |
|---|---:|---|
| Mac桌面Platform |160|已复用原Electron Main/preload/Host/desktopPlatform；真实模型无关的原窗口、连接、沙箱与浏览器链路已实测。Mac CUA/PiP仍受上游placeholder原生资源限制，不据160成员宣称全部可用。|
| Extensions / Views / Grants |28|原Supervisor、MessagePort、同Sandbox、私有UserOptions/账号/Agent及AppControl原factory已接；未对全部外部扩展做运行验收。|
| GenUI |6|原状态/文档/prepareSandbox已接真实Main注册，原guest实际渲染与Supervisor专项通过。|
| Plugin UI Bridge / Sampling / AppTools |18|原factory存在；缺同Sandbox及各executor真实MCP/Agent端口。|
| OAuth / OffPeak / Highspeed |17 /11 /5|尚无真实等价产品owner，不伪造OAuth token、套餐票号、加速卡或费用。|
| Share / Feedback / 客户端内容 |13 /15 /7|已接原factory与本站独立发布/工单owner，原事件、附件、取消与公开页有隔离专项；Share原生账本与导入仅ZCode当前同源adapter。|
| Voice / Provisioning / Bots |5 /2 /34|原factory与定向fixture已接；分别未验真实麦克风/ASR、远机、用户Bot平台。|
| Source远端发行 |—|原Supervisor源码已可重建；首次SSH/WSL/Docker部署的完整平台immutable archive/descriptor尚未产出。|

## 逐成员状态

| 状态 | 数量 |
|---|---:|
| `backend_owner_missing` | 87 |
| `client_projection` | 2 |
| `event_local` | 1 |
| `explicitly_unsupported` | 32 |
| `native_adapter_declared` | 105 |
| `native_contract_not_advertised` | 56 |
| `original_contract_not_advertised` | 1 |
| `original_directory_aggregate_wired` | 3 |
| `original_factory_source_wired` | 448 |
| `original_retired_contract` | 7 |
| `placeholder` | 10 |
| `wired_backend` | 5 |

原Task合同方法已全部登记，底层Agent依赖仍有缺口；原171公共Agent整factory已接同一NativeActors和Runs，创建、发送、事件及原浏览器/工作树链路有定向证据；成员数量不代替逐项业务证明。原Node当前53 owner/481声明；这些不是功能完成率。Electron原Main/preload/Host/Sandbox已实际装配，单一canonical后端保持；具体证明见electron-owner-reuse.md。

原platform事件只有listener、没有真实producer时仍明确标缺。传输fixture、description和mock不等于真实模型、远机或用户操作验收。具体Electron切点见[electron-owner-reuse.md](electron-owner-reuse.md)。

本批只重取独立临时profile/workspace的Node `runtime.describe`，Native逐executor描述仍保留前次快照并注明观察时间；未把未更新的Native清单冒充本批重新验收。Agent171与原Main产品入口已装配；dataRoot整体迁移、Mac原生CUA资源与远端发行依赖仍保留真实缺口。刷新入口：`scripts/refresh-service-interface-owners.py --local-description <隔离runtime.describe输出.json>`，保留757成员签名、65事件、聚合属性及既有Main/Native证据。
