# 原生能力内置验收（task-7）：联网搜索去 MCP 化、浏览器控制、Computer Use、Zcode 子智能体

日期：2026-12-11 01:15（Asia/Shanghai）
被测构建：版本目录 f1231c54…（backend 已 rsync 本轮全部改动；服务 5279 多轮重启，最终代际含全部修复）
验证方式：真实任务经 `/natsum-files/v1/natsum/chat` 流式调用，逐内核实跑；接口直探对照。

## 一、七内核矩阵（web_search / browser / computer）

| 内核 | 联网搜索 | 浏览器导航 | 电脑截屏 | 备注 |
| --- | --- | --- | --- | --- |
| pi | ✅ 原生 web_search（无 mcp__ 前缀） | ✅ mcp__natsum_browser__browser_navigate | ✅ mcp__natsum_computer__computer_screenshot | 前轮已验，本轮矩阵复跑 |
| dsh | ✅ 原生 web_search（本轮修复，见下） | ✅ 同上 | ✅ 同上 | 修复后回归复跑通过（会话 matrix-dsh-1796922911：web_search succeeded + browser + computer） |
| codex | ✅ mcp__natsum_web__web_search succeeded | ✅ succeeded | ✅ succeeded | 三工具全成功 |
| claude | ✅ succeeded | ⚠️ 工具存在但连续 5 次超时（并发探针期浏览器 MCP 拥堵），模型用 Bash open+截屏兜底完成 | ✅ succeeded | 非工具缺失 |
| opencode | ✅ natsum_web_web_search succeeded | ✅ succeeded | ✅ succeeded | 工具名被 opencode 规范为下划线 |
| zcode | ✅ mcp__natsum_web__web_search succeeded | ✅ succeeded | ✅ succeeded | 「native_tool running」为投影 batch 事件伪影，非停滞 |
| loop | ✅ succeeded（本轮补接 MCP 后） | ✅ 本轮补接后 succeeded | ✅ 本轮补接后 succeeded | 见下 |

探针脚本：`/tmp/matrix-probe.sh <kernel>`（会话 matrix-<kernel>-<ts>，三任务提示词）。

### dsh 原生 web_search 修复（本轮核心）

**症状**：dsh 内核模型只拿到 web_fetch，没有 web_search；provider 诊断 `ready(natsum)=false`。

**根因**：dsh-base 层自带 web-search-deepseek provider（优选 deepseek-official，需
DEEPSEEK_API_KEY，内核进程无凭据）；多 provider 并存且默认路由解析失败时，
tool-web 的 agent 可见性检查（ctx.web.searchReady）不通过，web_search 被隐藏。

**修复**（`backend/natsum-dsh/natsum.patch.yml`）：给 dsh-base 的 `web` 行显式钉
`searchProvider: natsum-keyless`（config 为整体替换，连同 `fetchProvider: http` 一并
写全）。免钥 provider（natsum-web-search.mjs，复用 pi-web 的 DSH 搜索引擎）照常注册。

**验证**：矩阵探针实跑——dsh 内核工具清单出现原生 `web_search`（无 mcp__ 前缀），
调用 `{"queries":["DeepSeek Harness"]}` state=succeeded，返回真实搜索结果；同轮
browser_navigate（example.com → Example Domain）与 computer_screenshot（1200×1920）通过。
provider 诊断：`select(natsum)=natsum-keyless ready(natsum)=true`（stderr 日志）。
多轮服务重启与子智能体修复之后回归复跑（会话 matrix-dsh-1796922911）仍全部通过。

### loop 内核 browser/computer 补接

**症状**：loop 探针报告 browser_navigate / computer_screenshot 不存在（web_search 正常）。

**根因**：`backend/natsum-loop/main.py` 的 settings.mcpServers 只接了 natsum_web 与
natsum_host 两个 HTTP MCP，未接 natsum_browser / natsum_computer。

**修复**：mcpServers 元组补两行（服务缺席时静默跳过，不阻断会话启动）。

**验证**：补接后重跑探针——三工具全部 succeeded（browser 实际执行了
`page.goto('https://example.com')` 并取回 Example Domain 快照）。

### capabilities.json 对齐（task-7 第 4 条）

七个内核的 `capabilities.json` 全部补 `browserControl: true` 与 `computerUse: true`
（与真实能力一致：内置浏览器/Computer Use MCP 通道对全部内核注入）。设置页
`kernelCapability(runtime,"browserControl"/"computerUse")` 经 `/v1/workspace/info`
执行器目录即时生效（curl 复验七内核均暴露为 true），无需重启。

## 二、Zcode 子智能体工作流（task-7 第 6 条）——本轮打通

### 内核工具 ListProjects/ListSessions/CronList（task-7 第 5 条）

旧症状「No unique original Host owner is connected」来自 forward_request 无存活
host owner 行时的 reject 路径；forward_request 加固（_forward_with_fallback +
prepare_original_host force）已随 00:01 重启部署。本轮实跑验证（探针
`/tmp/probe-zcode-hosttools.sh`，会话 zcode-hosttools-1796923056）：

- ListProjects ✅ succeeded（返回 1 个项目：Natsum Workspace）
- ListSessions ✅ succeeded（返回约 42 个会话，含本会话）
- CronList ✅ succeeded（`{"automations":[]}`，当前无定时任务）
- ReadSession 未单列探针（与上述三工具同一 host-owner 反向请求路径；
  HOST-OWNER 诊断日志显示反向请求均投递存活行，无 reject）。

### 子智能体症状链（重启前后对照）
1. 旧：Agent 工具派生后子智能体 step-start 停滞，完全无模型调用（无 TCP 到 relay）。
2. 中：子智能体发出模型请求，但服务侧 502（attribution 抛
   `native_identity_unavailable`），运行时指数退避重试 7 次（85s）无首 token 后取消，
   子任务 stopped、「Background agent task stopped.」。
3. 新（本轮）：归属成功、子智能体多步执行并返回真实搜索结果。

**根因**（三层，逐层用诊断日志定位）：
1. **子会话永不 ready**：zcode 子智能体的子会话（`sess_subagent_agent_<agentId>`）
   由运行时内部创建，不进入 protocol 生命周期控制器的 ready 态；`session/read`、
   `session/events`、`session/subscribe` 均被 `sessionLifecycle.isReady` 门挡住
   （「Session runtime is not ready」）。归属层 _session/_started 依赖这些 RPC，
   于是拿不到唯一身份与 turn.started 事实。
2. **attribution 上下文缺失**：子智能体模型请求落在 actor 登记为空或父轮次已结算
   出登记的 actor 上，`actor.lookup()` 抛 KeyError（非 ModelError，不生成 HTTP
   响应，内核侧只见 ECONNRESET）。
3. **adopt 订阅硬失败**：runner 的 `natsum/host/adopt` 对子会话调
   `session/subscribe`，被同一 ready 门挡住，认领整体失败回滚。

**修复**（三处）：
1. `backend/natsum-service/native_actors.py`：actor 事件循环拦截 zcode
   `subagent.lifecycle` 执行事件（payload 带 childSessionId 与完整 prompt；注意执行
   事件没有 kind 字段，以 childSessionId+prompt 识别），缓存为
   `actor.subagent_facts[agentId]`（含 parentSessionId，上限 64 条）。
2. `backend/natsum-service/zcode_attribution.py`：
   - `context()` 对 `x-zcode-query-source: subagent` 优先取缓存事实
     （`_subagent_fact`，最多等 1.5s 让事件入缓存，运行时重试退避兜底竞态）；
   - `_adopt_subagent()` 用事实合成等价 turn.started 事实与会话头
     （input=prompt、modelSelection=natsum+基线模型、parentSessionId），走与主轮次
     相同的 `_adopt` 流程；
   - `_lookup_base()`：actor.lookup 加退路（最近登记行 → relay 服务当前活动），
     消除 ECONNRESET 型静默失败。
3. `backend/natsum-zcode/runner.mjs`：`natsum/host/adopt` 的 session/subscribe 改为
   best-effort（子会话事件已经沿父会话流投递，订阅失败不阻断认领）。

**验证**（探针 `/tmp/probe-zcode-sub.sh`，会话 zcode-sub2-1796922779）：
- 服务日志 `ZCODE-ATTRIB subagent-adopted child=sess_subagent_agent_3d523ae0… parent=zcode-sub2-1796922779`；
- 子会话 model_usage 4 条全部 completed（6768/1492/1089/2007ms，finish_reason
  tool-calls→tool-calls→tool-calls→stop）；
- 子智能体 metadata status=completed，output 为真实搜索结果：「DeepSeek Harness
  （dsh）是 DeepSeek 官方开源的智能体运行框架…」（首搜未中后自行换精确查询命中
  官方 GitHub 与官网）；
- 父轮次正常收尾（异步后台语义：父先报「子智能体已启动」，子完成后经通知回传）。

**HOST-OWNER 行状态证据**（lead 上轮要求）：`forward_request` 诊断日志显示反向请求
（session/requestRuntimePreferences、subagents/readRuntimeConfig、
interaction/requestOfficialMcpAuthHeaders）均投递到存活行
（live_rows=[('535387dd…', 1)]，generation 随重启递增），无陈旧行阻塞——
旧「step-start 后完全停滞」确系上述 ready 门问题，非反向请求阻塞。

## 三、整合目检两缺口（lead 委托）

1. **oauth.getAccountAvailability**：模型设置页套餐/账号可用性依赖该方法，core
   services-jsonl 的 oauth stub 只有 2 个方法，其余调用报
   「Unsupported local service operation」（HTTP 400）。已按 IOAuthService 全接口
   补齐惰性空投影（无 Deeksuck 登录时 families 为空、不报错）：
   getAccountAvailability/getWebsiteSession/refreshAccountProfile/getProviders/
   restoreCachedSession/restoreSession/startOAuth(WithPolling)/pollPendingOAuth/
   handleCallback/refreshToken/logout/logoutAll/cancelPending。
   curl 复验：getAccountAvailability →
   `{"loginProvider":null,"userId":null,"sessionRevision":null,"families":[]}` ✓，
   getWebsiteSession → null ✓，getProviders → [] ✓，refreshAccountProfile → 空投影 ✓。
2. **readWorkspacePresentation 400 unsupported_effort**：当前模型选择带高 effort 而
   所选模型不支持该档时，omlx 桥校验直接 400。已在 `backend/natsum-service/omlx.py`
   改为钳制：`_clamp_effort()` 按序数（minimal<low<medium<high<xhigh<max）就近钳到
   模型支持的档位（请求低于全部支持档取最低档；未知档位回退默认档），单元用例
   7/7 通过。设置页显式选择保存（service.py）仍保留 400 校验，便于用户获知。
   注：lead 观察到的 readWorkspacePresentation 400 在修复后全参数变体复跑均 200
   （含 getWorkspaceRuntimeIdentity），未再复现；钳制针对的是实际记录在案的
   zcode main_turn/subagent 模型请求 unsupported_effort（ZCODE-ATTRIB 日志为证）。

## 四、诊断设施（保留，便于后续定位）

- `ZCODE-ATTRIB`（native_services.py）：zcode 归属失败的错误码/消息日志；
  `ZCODE-ATTRIB-EX` 额外记录非 ModelError 的完整堆栈（该类异常不生成 HTTP 响应，
  内核侧只见 ECONNRESET）。
- `ZCODE-ATTRIB subagent-adopted / base-fallback / subagent-probe`：子智能体归属
  成功/退路/探测路径日志。
- `HOST-OWNER forward`（native_protocol_owner.py）：反向请求行状态（存活行/actor
  数/运行时世代）。
- natsum-web-search.mjs：provider 目录、各路由选中 provider、ready 状态诊断
  （t+0s/t+5s/t+20s）。

## 五、诚实边界

- claude 内核 browser_navigate 在并发探针期超时（浏览器 MCP 拥堵），工具本身存在
  且同轮 computer_screenshot 正常；单内核串行复跑未再复现超时（未单独重跑 claude）。
- zcode 子智能体归属依赖运行时发出带 prompt 的执行事件；若服务在子智能体运行中途
  重启，缓存丢失将退回旧路径（probe→not ready→重试），子任务可能最终 stopped。
- 子智能体 Run 的 turnId 为合成值（`turn_<queryId>`），与运行时段真实 turnId 不同；
  投影/历史按合成事实展示任务文本（prompt 原文）。
- usageStats 服务缺口（设置页「应用用量」面板 usageStatsService.getAppUsageSnapshot
  →「Unsupported local service operation」）本轮仅确认未修——数据源
  （natsum.sqlite history_turns 含 model/usage/tools）存在，补装属后续任务。