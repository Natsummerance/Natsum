# Natsum 本地模型接入

由本机服务只读查询 oMLX 目录、Splash 引擎状态与服务配置，模型 ID 和思考档位来自真实策略。仅向已经驻留、当前选择的模型提交用户请求。鉴权留在服务端。本地入口沿用 Gloom 的输入、思考档位、消息与工作区组件，原生 Agent 入口不注入本地会话上下文。

Natsum 服务端持有运行、事件序号与历史写入权；会话适配器保留显示投影和请求 ID。原 Composer 提交本轮和已完成的历史轮次，顺序消费 NDJSON，映射成 Gloom v4 时间线行。失败或中断内容不进入下一次推理。同一会话只允许一个活动请求。`runsEnabled` 时，新客户端从 `runs snapshot` 恢复同一任务，按 `sequence` 排除式续订事件；断流只重连订阅，不重发模型请求。服务端 `run_end` 是最终轮次投影，客户端不重复写历史。关闭页面只退出订阅；只有用户明确停止才发送取消。已选其他会话不被外部新任务抢占。主栏、手机与 Dumps 插件共用同一服务端运行。

服务端按工作区、会话、内核与模型/账号/权限/预设/系统指令签名保留原生进程。`done` 只结束当前轮，下一轮复用原生会话；主回复完成后不把仍在运行的原生工具强制标记取消。后台工具和待答交互继续写入同一服务端记录，前端每两秒按递增序号合并已完成轮次，避免覆盖当前新轮。原生会话总后台计数作用于该会话各轮，真实工具事件仍保留各自请求归属；没有原生关联 ID 的后台模型流不声称逐轮精确归属。

原生 ledger 导入由 history.load 返回原 nativeRows 与 nativeImport 来源、观察时间、observedHistoryRevision 和 coveredRequestIds；这些行保留原 rowId/turnId、sharedContext、附件及 assistant-first 结构，不能生成空用户轮或猜测模型标签。主聊天缓存保留整份导入元数据，以原行作为显示主投影，只补未被明确 coveredRequestIds 覆盖的真实 Runs。观察到的 History revision 不是原子覆盖水位，不按它猜测请求归属。turns 仍只包含实际 Runs，用于请求和统计；重新打开、刷新和覆盖范围更新不重复追加展示行。

验证覆盖本机免登录、断线、模型切换与原生滑块、真实 Qwen4 流式回答、对话续接、项目内文件和插件生命周期。真实服务不可用时明确说明。

模型身份由 `provider + id` 组成，本机目录与 DeekSuck 目录不得因模型 ID 相同而互相替代。恢复账号、登录、注册和退出后刷新目录；退出后的远程模型不能沿用旧的可发送状态。工作流角色使用带供应商前缀的模型名时，应解析该前缀而不是强制使用当前供应商，未指定供应商时继承当前选择。

本机模型的名称、客户端上下文和输出预算动态参考当前 Pi 的脱敏模型配置，并受实际服务上限约束；不复制 Pi 凭据，不恢复已删除模型。首轮成功后由服务端异步调用现有本机 9B 辅助服务生成标题，正文不等待标题任务。标题只在对应首轮且尚无生成/自定义标题时提交；用户改名优先，失败保留原名，不回落聊天模型。服务端 `historyRevision` 变化后客户端刷新实际标题，所有窗口和手机共享同一持久标题。

Mac 原生 WKWebView 没有 Electron 的 vibrancy 底层。Natsum Mac 外壳使用已有主题的不透明背景和侧栏颜色，避免透明根节点及半透明外壳与 WebKit 白色底合成灰栏；不改变布局或主题色值。

## 项目登记与工作区导航

项目由现有 Gloom ProjectService / SQLite 保存；Natsum 不再生成只有当前目录的临时项目服务。原项目编辑器使用 Host 的 readDirectory 浏览本机目录，保存前由 Host 校验目录。添加、改名、置顶、排序、移除和恢复均走原服务。普通移除只软删除项目登记，保留目录、文件、roots 和会话归属。独立的数据统计与彻底清理入口复用原工厂、原确认界面与原软删前提，由 Host 拒绝仍登记的项目及非自有 profile，不能把普通移除升级成数据清理。

打开项目草稿或历史任务时先用 workspace.info 验证已登记目录，再导航到该目录的 Natsum controller。请求用 X-Natsum-Workspace 传递编码后的目录；服务端按请求选择独立 workspace / history / runs 上下文，不改变全局根目录。切换只退出旧页面订阅，不取消服务端任务。项目目录全局共享，当前工作区未持久化的运行投影与原项目树按任务身份合并。

最小验收：原目录浏览器添加合成目录；项目出现；打开后实际 workspace.info、文件与会话请求使用新目录；改名和刷新后持久；移除后项目消失，磁盘标记文件与合成历史仍存在；同菜单方法不能出现 undefined。

## 原服务方法与事件

已装配的 Gloom 服务经原 ProxyChannel 转发方法、普通事件和动态事件，不把事件误当异步 RPC 方法。每个订阅拥有客户端生成的 ID，服务端暂存带 sequence 的帧，客户端按处理完成的序号确认；事件轮询即时返回，空闲退避至 500ms。取消订阅、切工作区和关闭页面只释放自己的监听，不停止后台任务。嵌套 Uint8Array 保留字节语义，服务失败以真实错误返回。原 TerminalPanel 直接消费真实终端服务，不能把只读沙盒终端当作完整终端。

连接后所有原 IServiceAccessor 槽由原声明自动生成目录，部分已注入对象缺失的成员也继续走同一原 RPC。windowProjectDirectory 保留原三个 owner 的聚合。未装配 backend 必须给真实 integration error，不返回静态空数据，也不因属性缺失导致 TypeError。这是传输合同覆盖，不代表所有业务已实现；原内核能力显隐仍读取实际 capabilities。

事件控制请求包含目标 service，确保不同工作区也在正确的 owner 上 poll / unsubscribe；Native agent/session/tasks 调用按当前所选 executor 发出，但已登记的订阅保持原 producer。缓冲溢出明确报告错误并停止该订阅，不截断为成功，也不取消原生任务。长 Git 与模型业务调用不施加固定 15 秒超时，保留原 RPC 的显式取消语义。

事件注册遇到永久 4xx 或明确 501 时报告原错误并释放 ACK 等待，不能无休止重试而卡住该服务后续方法；临时网络或 503 失败继续用同一订阅身份重连。

## Dumps 原生远程协议

DSH 选中且原 nativeRemote 服务已装配时，Dumps 原客户端通过原 createWebConnectionRpc 调用同一持久 DSH actor 的 Typert Gateway。保留完整 client-request、rpcId、命名参数、结果 codec 与 multipart 字节，不把业务返回值直接 JSON 化。动态声明的方法也交给原实时 registry 解析，不用前端静态方法表作为允许清单。Natsum 已拥有的会话运行、工作区历史、账号和模型选择继续由其唯一 owner 处理，不能因接入网关另开不受 Runs 管理的对话或混用 DeepSeek 官网账号。

流订阅先完成原事件监听登记，再打开原流；按 stream id 路由原编码帧，uplink 每项等待原消费 ACK。结束 uplink、取消订阅与取消业务调用分别传递。关闭页面只释放本页面的流与监听，不关闭 actor 或后台任务。编码错误、原生权限失败和缓冲溢出均保留真实错误。仅安装目录和声明数量不等于逐功能验收完成。

原 Connection 的普通 RPC 与注册的二进制 HTTP 路由统一使用受限同源原始字节流入口，浏览器 Blob 直接作为 body，原 Response.body 流直接交给原解析器，不经 JSON/base64 或整块 arrayBuffer。请求冻结工作区、会话和执行器身份并携 HttpOnly Cookie 与显式 intent；旧流的推送与取消仍回到原会话，不能随当前页面选择改变目标。GET/HEAD 由外层 POST 承载且不添加 body。载体不以固定 JSON 请求容量冒充原导入器容量；部署代理的实际请求限制须单独核对。Creator 使用原 evaluator、原 host.call 与原样式生命周期；真实文档 CSP 保留该原 Function 执行路径。

```mermaid
sequenceDiagram
  participant UI as 原 Dumps Typert 客户端
  participant Wire as 原 createWebConnectionRpc
  participant Host as Natsum 消息端口与服务事件桥
  participant DSH as 同一原生 DSH Gateway
  UI->>Wire: 原命名参数与 codec
  Wire->>Host: client-request 或 stream/open
  Host->>DSH: nativeRemote 原 wire
  DSH-->>Host: 原响应 bytes / 已编码流帧
  Host-->>Wire: Response / stream id
  Wire-->>UI: 原结果解码
```

## 个人模型配置

原 ProviderRuntime / Registry / 文件仓储拥有完整配置 CRUD、校验、revision、事件与参数映射；存储只在 Natsum 私有 profile/providers.json，不读取其它应用的配置或凭据。静态模板保留原非 Gloom personal templates 和模型规则，不装配 Gloom cloud remote/environment 轮询。托管本机和 DeekSuck 模型仍由其实际服务目录管理。

配置同步使用同一个 ProviderRuntime、个人仓储、设置和凭据 cipher 的私有端口，不能另建第二份 Registry。Source / Target、原子提交与 CAS 回滚、远端执行器和同步 lane 均复用原实现；真实 Source 连接上下线注册或释放该连接的 lane，配置成功提交后通知同步，重试沿同一 lane。Target 只在受信 Source Host 合同内注册，不通过普通前端 RPC 暴露凭据材料。DeekSuck 网站 Cookie 不进入同步信封；无连接返回原协调器的真实无 lane 状态。

内部 routes 和原 CEL 参数映射只交给 Python 执行桥，不作为公开前端服务。正式请求冻结完整路由配置，后续改 key、endpoint 或模型选项不改变已经运行的 actor。设置页保留原 owner 配置编辑语义；DeekSuck 网站会话 Cookie 不进入个人 Provider 配置。用户明确点击模型测试才经正式 modelText 执行；元数据读取、增删改和构建不发推理请求。实际选择按工作区保存为 gloom.nativeModelSelection，保留完整 options。

```mermaid
flowchart LR
  UI[原模型设置界面] --> RPC[原 ProxyChannel]
  RPC --> Settings[原 ProviderSettings]
  Settings --> Registry[原 Registry 与私有文件仓储]
  Registry --> Events[序号事件与 ACK]
  Events --> Refresh[刷新实际模型目录]
  Registry --> Internal[内部路由与 CEL 映射]
  Internal --> Relay[Python 正式模型执行桥]
  Relay --> Frozen[冻结配置的原生 actor]
```

## Bot 与本地语音

Bot 保留原服务的绑定授权、队列、原任务流、权限和第三方 provider。验收需等待原 provider 实际投递最终回复与原完成广播，不能以模型请求已经发送作为成功。

语音输入保留原五个方法、事件、替换录音与取消语义，连接现有 VoiceStudio 的本机转写接口。先读手动状态及只包含已加载对象的模型目录，确认对应 ASR 已驻留，再使用精确的驻留 key 与模型保护头发送。打开界面、选择或开始录音均不自动启动服务、加载或下载模型。录音期间只缓存 16kHz 单声道 PCM16LE；finish 后完整包装 WAV 并调用原批量 ASR，保留最后音频包。这是录音后转写，不承诺实时逐字结果。取消关闭自己请求的响应流，交由原 ASR 推理队列处理取消，不停止共享语音服务或卸载模型。未驻留、连接失败与原推理错误沿原事件分类返回。

## 客户端内容发布

ClientConfig、ClientScenes、MarketingTouch 和 CloudContent 复用原完整工厂及缓存、schema、作用域、资产哈希与内容包租约。它们只访问当前 DeekSuck 固定来源的真实发布 owner；不同账号的快照和投放 scope 隔离，Cookie 不伪装成 Bearer/JWT。

网站单独保存管理员可发布、更新、撤销的配置/场景/投放，以及受控的不可变哈希资产；私人作品 API 不作为发布源。默认配置来自明确版本化的 Natsum 发布策略，不生成默认营销、套餐权益或场景。未发布类别返回真实 404；资产仅在被当前发布引用时公开，撤销后不可继续下载。客户端不返回固定成功空场景，远端失败保留实际错误。营销确认只记录该网站账号对真实已发布活动的操作，不生成套餐或积分。

## Pocket

独立局域网 Pocket 复用 DSH Pocket 0.0.7 的配对网关、签名设备 Cookie、设备登记与 PWA，代理同一 Natsum 工作区服务。网站入口采用已登录账号绑定设备的 Chisel 通道，无须额外配对。手机使用现有 Gloom 响应式界面，`__NATSUM_POCKET__` 入口不冒充桌面。网站 `/natsum/` 挂载通过 `__NATSUM_BASE_PATH__` 指定同源前缀，文件、聊天、审批、账号、终端与插件资源必须遵守该前缀。同源接口携带 HttpOnly 的站点账号或设备 Cookie，桌面也能在登录后访问账号模型。配对码及设备管理记录仅保存在本机私有状态目录，不公开管理接口。

## 账号绑定的远控状态

网站 Pocket 的设备挂载由站点按账号及安装实例分配。浏览器在同一来源下保留多个挂载时，草稿、输入历史、最近会话、布局中的会话绑定及等待回执的命令必须按当前挂载分别持久化。即使项目目录与会话 ID 恰好相同，也不能从旧挂载或无归属的历史键认领内容。回到原挂载可以继续未发送的输入。切换设备不会清空其他设备、桌面或站点的存储。挂载标识仅用于前端分区，授权仍由网关与桌面核对。

```text
站点授权的设备挂载 → 当前网页的本地存储分区
                   → 工作区握手 → 桌面已有会话和运行序号 → 手机投影
短时掉线 → 保留当前输入和订阅 → 同一挂载恢复只读握手及快照 → 接回运行
明确失权 → 卸载当前投影并释放订阅 → 返回 Pocket
```

手机切回前台时，如果网络暂未恢复，文件请求或刷新模型所用的工作区握手失败只影响本次查询。页面保持同一会话，联网后刷新。首屏握手遇到连接故障可有限重试，链接恢复时立即重试只读握手；明确拒绝的项目不重试。恢复不重发聊天、审批或模式写入。桌面仍使用原有文件服务断开语义。验收覆盖同浏览器的双设备同名工作区和同 ID 会话、短时断网期间切回前台、失权后旧视图清除及原挂载恢复草稿。

内置网页构建在入口记录原生 Dumps 脚本、React 依赖和预览工作线程的 SHA-256。会员网关仅在桌面入口与站点构建一致、路径在内置清单内、文件内容匹配且设备授权仍有效时复用本站副本。带版本参数的 React 文件还要核对原生启动清单。版本不同、分段读取及自定义扩展继续由原桌面提供。网页账号、用户插件和工作区内容不进入该清单。

网站 Pocket 的项目、目录和设置等面板查询同时最多执行三项。聊天、问答、权限和有副作用的操作不进入此队列。每个执行器的同一事件队列一次只发送一批轮询，每批最多 32 项。等待期间新增的订阅沿用各自游标。切核时最后一个监听退出才取消该批请求。远控页面意外关闭后，原生 Agent 连接保留 120 秒的重连窗口，定期释放空闲连接，保留未完成调用和共享任务。聊天、权限和问答独立发送，优先级高于后台轮询。网站的模式请求最多等待 45 秒，超时后只读回最新授权。本机保持 15 秒超时。

网站同一设备重新登记后，旧连接的回执可能带有 `409 device_reconnected`。只允许 Pocket 的握手和事件订阅恢复。事件按原 attachment、订阅 ID 和已应用游标继续轮询，服务端明确关闭订阅后才申请新 ID。其余 409 拒绝不会触发自动重订阅。

有效 DeekSuck 登录和选用 DeekSuck 模型共同构成会员远控通道的启用条件。退出账号或切到其他供应商时停用通道；模型目录刷新不代用户恢复已经手动停用的通道。账号对话框沿用现有布局，展示服务端确认的在线状态、所属账号和设备名，提供手动停用入口。状态未知或读取失败应明确显示，不能把本地用户资料当成服务器已绑定的证据。会员网站只访问本账号授权设备；管理员现有本机 Pocket/配对入口保留。

Natsum 的套餐入口打开 DeekSuck 实际网站套餐与充值页，不查询其他供应商的 Coding Plan。未登录时提示登录且不发套餐请求；登录后通过本站桥接查询 `/api/recharge` 与 `/api/overview`，展示原网站返回的当前档位、充值档位和订单。网站请求失败保留其真实错误，不生成假套餐，也不在站点失联后启动另一个本地站点替代。

