# Gloom 宿主层字符串审计清单（批次 1）

时间：2026-12-11 20:20 (+08:00)
方法：扫描 `frontend/gloom-app/packages/web/src/natsum-*.{ts,tsx}` 中全部含中文的字符串字面量，
逐条与部署 bundle（`versions/f123…/frontend/gloom-app/natsum-web-dist/assets/*.js`，即 NATSUM 化后的
ZCode 产品文案）比对；不在产品文案内者记为宿主层字符串。原生对照来源：
`/Users/summer/Public/program/Pi/Test/ZCode/packages/ui/src/i18n/locales/zh-CN.ts`、
原生 Electron renderer bundle、`frontend/references/dumps/packages/client/*` 插件 dump。

初扫结果：68 条 / 13 文件。

## 批次 1 已替换（本批编辑）

| 文件 | 原宿主串 | 处理 | 原生依据 |
|---|---|---|---|
| natsum-agent-controls.tsx | ` 项执行中`、` 项操作` | 删除未挂载的 `AgentControls` 聚合芯片组件 | 原生 renderer bundle 无此芯片；运行中工具与子代理由原生时间线行/子代理卡片承载 |
| natsum-plugins.tsx:30 | aria-label `会话模式与轨迹` | 删除（原生插件座位容器无 aria-label） | 原生 renderer aria-label 清单无对应容器标签 |
| natsum-plugins.tsx:38 | placeholder `设定本次会话的目标` | 删除（原生目标输入框无 placeholder） | ZCode 目标输入无 placeholder；aria-label `会话目标` 为原生标签，保留 |
| natsum-plugins.tsx:75 | `加入下一轮` / `移除引用` | 改为 `添加到当前任务` / `移除附件` | `chat.selections.addToTask`=「添加到当前任务」；`chat.attachments.remove`=「移除附件」 |

## 保留（宿主专有面，无原生对应物）

- **模型侧提示词包装**（非 UI 文案）：natsum-chat.ts:620 `引用的会话选区和批注（仅作上下文）`、
  natsum-text-attachments.ts:188 `用户附加的文件（内容为用户提供的数据）`、
  natsum-dumps-settings.ts:77 `完成以下任务。`。原生以结构化 part 发送附件/选区，DSH 内核需文本包装。
- **宿主桥接诊断**：natsum-files.ts（`Natsum 不支持此文件操作：…`）、natsum-native-platform.ts
  （`当前 Natsum 宿主未提供此平台能力：…`）、natsum-offline-services.ts（`Natsum 未连接：…`）。
- **Natsum 专有设置/分享面**：natsum-service-settings.tsx（Deeksuck/oMLX/Splash/模型清单等 8 条）、
  natsum-share-page.tsx（分享页与 DeekSuck 登录 4 条）。
- **工作流扩展面**（原生无编辑器面板，仅 timelines 卡片）：natsum-workflow-panel.tsx 7 条、
  natsum-workflow-store.ts 35 条、natsum-workflow-presets.tsx 3 条。
  其中 natsum-workflow-presets.tsx 的 `工作流看板`/`无法显示这项看板定义`/`此看板未提供显示定义`
  与原生插件 bundle `natsum-workflow-presets-he9vxHv3.js` 逐字一致，属原生派生，保留。

## 已核对为原生（初扫误报/无需改）

- 权限菜单标签：`仅可查看`/`工作区内修改`/`完全权限` 来自原生插件 `ui-permission-presets`
  locales.ts，部署 bundle 已含；后端目录只下发机器值。
- `缓存命中` 为 DSH 轮尾用量原生键 `message.turnUsage.cacheHit`（用户明确要求保留）。
- natsum-account.tsx、natsum-deeksuck-pages.tsx、natsum-dumps-remote.ts、natsum-dumps-terminal.ts、
  natsum-mcp.tsx、natsum-settings.tsx：初扫零宿主串。

## 复扫命令

```bash
# 与审计同逻辑的复扫（需部署 bundle 后运行）
python3 - <<'EOF'
# 见会话记录：提取 natsum-* 中文串 → 与部署 assets/*.js 比对
EOF
```
## 批次 1 验证（2026-12-11 20:26 +08:00）

- 重建：`NATSUM_FILES_EMBEDDED=1 vite build --config vite.natsum.config.ts`（7.67s，bundle 哈希
  `natsum-B5OoUCgE.js` 不变——被改字符串全在死代码模块，tree-shake 后内容等价，属预期）。
- 部署：rsync --delete 至 versions/f123…/natsum-web-dist；回滚备份 `natsum-web-dist.bak-20261211c`；
  清除更早的 `bak-20261211`、`pre-ui-fix`（约 892M）。
- 服务：旧 PID 47198 停止，新 PID 55071，端口 5279，/natsum.html 200。
- 活体复验（Playwright，artifacts/verification/15-batch1-menu.png、16-batch1-session.png）：
  加号菜单为原生 ADD/PLUGINS 结构（Attachments、Goal、官方插件条目、@/ / $ 提示行）；
  对话框占位、Computer Use 入口、模型配置行、DSH 底栏统计均为原生；
  权限座位显示原生插件标签「完全权限」。
- 残留控制台错误（非本批引入）：两条 409 设置补丁冲突（gloom.locale zh-CN expectedRevision）；
  ZCode CDN 插件图标被 CSP 拦截（原生插件自带外链）。

## 批次 2：输入框上方排布（2026-12-11 20:31 +08:00）

用户规则：开始对话后「选择对话/项目」栏消失；开启目标或计划时胶囊紧贴输入框。

- 根因：宿主注入的本地会话在 SessionPane 中 `sessionId===null`（走草稿分支），
  `contextHeader`（ProjectComposerMenu 工作区芯片行，即「Select project」栏）只按
  `isDraft` 门控，故对话开始后仍残留。同文件 `centered` 与草稿推荐提示已用
  `localHasRows` 判定「已开始」，contextHeader 漏了同一门控。
- 修复：`packages/ui/src/v4/SessionPane.tsx` contextHeader 增加 `!localHasRows` 门控
  （与 centered/草稿推荐提示同规则，原生「非草稿即消失」语义在宿主注入面的等价实现）。
- 部署：bundle `natsum-B4aVDqjx.js`，服务 PID 57353。
- 复验（artifacts/verification/17-goal-form.png、18-goal-capsule.png）：
  已开始的会话中「Select project」栏计数 0；开启目标后 Goal 胶囊渲染在输入框
  紧贴上方（composer 卡片首行），工具栏在其下。

## 批次 3：工作流扩展面文案（2026-12-11 20:44 +08:00）

范围：natsum-workflow-panel.tsx（7 条）、natsum-workflow-store.ts（35 条）、
natsum-workflow-presets.tsx（3 条，原生插件逐字文案，保留）。

状态事实：该簇自段 17 移除宿主 savedWorkflows 注入后**无挂载点**（原生
SavedWorkflowsSection 接管设置页工作流标签；后端 workflows/* 八方法继续服务原生中枢）。
故本批为孤儿代码的术语债偿还，bundle 无可见差异。

术语对齐（原生词汇来源：workflows.hub.*、chat.toolCall.workflow.card.*、
chat.toolCall.workflow.run.status.*、chat.attachments.maxFileSize 族）：
- 定义→工作流/脚本：保存定义→保存工作流、导出定义→导出、脚本标签、
  「已保存当前工作区的定义」→「已保存当前工作区的工作流」
- 检查→编译（原生：编译反馈/工作流脚本编译失败/已无法编译）：
  检查定义→编译定义、检查中…→编译中…、原版编译与分析通过→编译通过、
  定义不能执行→工作流脚本无法编译
- 运行措辞：「请核对参数与模型，然后点击「运行已检查的定义」。」→「核对参数与模型后即可运行工作流。」
- 尺寸提示套原生 maxFileSize 句式：工作流文件不能超过 128 KiB
- 状态词套 run.status.*/card.* 族：工作流失败 ·→工作流出错 ·、
  停止状态未确认→停止中、停止请求已发送，状态待确认→停止中，状态待确认、
  页面已中断，未重发模型请求→工作流已中断，未重发操作、
  工作流轮次已中断→工作流已中断、工作流结束但未返回结算事件→工作流已结束但未返回结果
- 宿主行话清理：归属不符→不匹配（事件/步骤）、驻留→本机模型、
  从本地工作流库移除 X？/保留/确认移除→删除工作流 X？/取消/删除工作流（套 card.delete）
- 步骤→阶段（原生 phase 词汇）；最终结果→运行结果；编辑说明与参数声明→编辑说明与参数；
  执行前因果图→运行前预览；删除全角空格前缀「　脚本指定模型：」

部署：bundle `natsum-DJNcbXYd.js`（rsync 同步，服务 PID 57353 无需重启，静态按请求读取）。
哈希全链 ripple 根因：share-dialog-noise.png 与 -light.png 字节相同，Vite 内容去重
按迭代顺序翻转基名，与内容无关；已核对归一化后新旧主 bundle 仅该资产名差异。

## 批次 4：「服务端」提示族清除（2026-12-11 20:52 +08:00）

用户指出：其他 harness 没有「暂时无法恢复服务端运行，请刷新后重试」这类提示；
ZCode 全仓 0 处。原生断连词汇为 chat.error.connectionLost「与代理的连接已断开」
＋可操作重试按钮（onReconnect/reconnectLabel），而非被动「刷新后重试」。

- natsum-chat.ts:387 恢复失败 catch：删除被动提示，仅保留 console.error 诊断。
- natsum-chat.ts:465 重连瞬态提示 → 原生「与代理的连接已断开」。
- natsum-chat.ts:536 中断 turn 错误 → 「已请求停止，状态待确认」（去「服务端」）。
- natsum-offline.tsx:181 工作区失配 → 「工作区未切换到所选目录」（去「服务端」）。

架构说明（应用户质询）：「服务端」= natsum-service Python 进程（5279）。本构建把产品
拆成三段：静态 web bundle ↔ Python HTTP 服务（历史库/模型/MCP/CUA/DeekSuck）↔ DSH 内核。
聊天客户端层把第二段当远端服务器写，恢复失败即弹被动提示；原生 ZCode/DSH 把 UI 与
agent runtime 装在同一个应用里，断连走桥内静默重订阅＋可操作重试，故无此类提示族。
拆分本身有据（web bundle 无法进程内容纳历史库/MCP/CUA），但失败 UX 应第一天就对齐原生。

部署：bundle `natsum-CzxCJPqL.js`；服务 PID 57353 无需重启。复验：部署 bundle 内
「暂时无法恢复服务端运行」0 处、「与代理的连接已断开」1 处、「工作区未切换到所选目录」1 处。

## 批次 5：孤儿工作流簇删除（2026-12-11 21:00 +08:00）

用户裁决：整簇删除。删除文件（引用闭合在簇内，无外部消费者）：
- packages/web/src/natsum-workflow-panel.tsx
- packages/web/src/natsum-workflow-presets.tsx
- packages/web/src/natsum-workflow-store.ts

保留（仍有原生消费点）：后端 workflows/* 八方法（原生 SavedWorkflowsSection 使用）、
<workspace>/.gloom/workflows/ 落盘目录、原生工作流时间线卡片与设置页中枢。

部署：bundle `natsum-BACskkgl.js`（rsync 同步，服务 PID 57353 无需重启）。
复验：部署 bundle 内 编译定义/顺序工作流/载入工作流看板 均 0 处；
「运行工作流」1 处为原生键 tool.title.workflow；冒烟测试 timeline+composer 正常，
Select project 栏 0，仅余既有两条 409 设置补丁冲突。

## 批次 6：服务端归入应用自有集成（2026-12-11 21:15 +08:00）

用户裁决：服务端就是应用自己的集成，不需要拆分。

事实链（main.mjs 99 行）：Electron 主进程 spawn `desktop.py --json`（应用自有启动器），
desktop.py 持有 launcher.lock、附着或启动 service.py、写 process.json；主进程校验
process.json/receipt/工作区/info/gloom describe 后导入 bootstrap 开窗。此前服务是我
nohup 的 service.py，绕过该链；process.json 残留 pid 12241 使 desktop.py 误走附着分支。

执行：
- 停 nohup 服务（57353）及其子进程；清除陈旧 process.json。
- 以应用自有入口 `Resources/python/bin/python3.13 -I desktop.py --json` 启动：
  产出自有运行时 pid 62213（owner:true），重写 process.json 与 source-owner.json
  （ownerPid=62213=nodePid 链一致）。
- 回收 12+ 个 PPID=1 的旧代 node 进程（services-jsonl / native-server 世代）；
  现存唯一子进程链 62213→{62214,62226,62229}。
- 复验主进程附着不变量：workspace/info root==record.workspace ✔；gloom describe 200 ✔；
  record.pid==receipt.ownerPid==62213 ✔；workspace 一致 ✔；浏览器面冒烟 timeline+composer ✔。

残留（如实记录）：
- Electron 窗口在我这个 shell 上下文无法常驻（open -a / open -b / 直跑二进制均
  exit 0 无进程无崩溃报告——GUI 会话 bootstrap 限制）。用户从 Dock/Finder 打开应用
  即走已验证的附着链接入 62213。
- 进程边界物理上仍存在（desktop.py 拥有的 Python 服务 + node 内核）；
  「把服务收进单一宿主进程」的更深处手术仍为可选项。

## 批次 7：前后端一体（2026-12-11 21:07 +08:00）

用户裁决：前后端绑定在一起，和 ZCode 一样，完全不会出现"服务未连接"。

- **应用壳监督**（packaging/Mac.swift）：Desktop 增加 5s 拍监督循环；服务进程死亡即
  重启 desktop.py 并 view.reload()，「服务未连接」对用户不可见；仅首次启动失败才
  弹原生错误框退出。实测：杀服务 9s 内自愈（78361→78779），describe 200。
- **启动全有或全无**（natsum-offline.tsx）：工作区信息/模型目录/偏好/运行时目录任一
  失败即整体失败；自动重试 5 次（3s 拍，与监督周期同拍）；耗尽才露原生失败面
  （chat.error.connectionLost「与代理的连接已断开」＋common.retry「重试」）。
  删除部分状态条「文件服务已连接，模型与任务未连接」/「本机工作区服务未就绪」。
- **worker 回归修复**（应用自有服务继承 launchd PATH 无 node 所致）：
  service.py 启动 pin 捆绑 node 目录；history.py LocalWorker 优先捆绑 node；
  upstream-window-controller.mjs 补导出 conversationSnapshotSchema/TopicFrame/TopicWireFrame
  （native-projection.mjs 链接失败使 worker 启动即死）；services-jsonl.mjs ownedPath
  与 local_features.py NATSUM_EXTRA_OWNED_ROOTS 回补仓库（段 19 修复只打在 f123 版本目录）。
- 复验（artifacts/verification/20-integrated-boot-023.png）：无状态条、无模型加载失败
  提示、模型 Qwen4-35B-A3B 装载、任务列表 7 条。残留控制台：2×409 设置修订冲突、
  2×404 nativeFetch（浏览器面的宿主桥接探测，应用壳内走原生端口不请求）。
- 发布：v0.2.3（build 15）tag＋release＋四资产上传完毕；应用从 0.2.3 staging 重装，
  版本目录 5eeedd09，服务 pid 80274。

## 批次 8：窗口判定（2026-12-11 21:38 +08:00）

用户裁决：要能拖动，但只有顶部；其他地方不能随便拖动窗口。

事实链（逐层探针实证）：
- WKWebView 内部 content view 先吞 mouseDown，WorkspaceWebView 子类覆写进不了
  事件路径；此前"成功拖动"实为原生标题栏（顶 28px）在起作用。
- 改本地事件监视器（addLocalMonitorForEvents）在吞事件之前拦截。
- 判定缓存：DOM 交互元素矩形（button/a/input/role=button/role=tab/contenteditable/
  data-no-drag）与顶栏 42px 相交者缓存；5s 拍刷新（didFinish+0.5s 一次太早，
  React 未挂载 rows=0）；tick 刷新曾依赖 service 存活，attach 路径 owner=false
  使 service=nil、缓存永空——已解耦。
- WKWebView 为 flipped 坐标系：convert 结果 top-origin，判定改与 DOM rect 同向。
- performDrag 在本窗口即刻返回不跟手；改手动拖动：down 记起点、dragged 逐帧
  setFrameOrigin、up 结束。仅顶部判定区非交互点接管；中部/其余透传。

实测：顶栏拖动 837→747、686→656 精确跟随；中部拖动窗口不动；
顶部 tab 点击切换正常（监视器不吞交互元素）。

发布：v0.2.4（build 16）tag＋release＋四资产；应用重装自 0.2.4 staging，
版本目录 80961b05，服务 pid 94079。

## 批次 9：状态行占位与轨迹目录垃圾话（2026-12-11 21:56 +08:00）

用户裁决：中断行组件直接删；「当前工作区的会话没有进入插件目录」要么做好要么说清楚。

- 「原生任务中断，未自动重发操作」来自 runs.py 的 terminal error → turn.error →
  natsum-chat.ts notice 回落链（last?.error），霸占输入框上方状态行（胶囊位）。
  修复：notice 回落去掉 last?.error；状态行只留给胶囊与真实瞬态提示。
- 「当前工作区的会话没有进入插件目录」来自 dumps 运行时（frontend/dumps-host/public/
  runtime.js）：主视图挂载会话时宿主 session.list 目录缺席即抛错。宿主 listSessions
  走逐会话全量快照路径（session_infos→session_snapshot→_facts），实测可挂 >150s。
  修复两层：运行时目录缺席回退 {sessionId:id}（主视图按 id 挂载本会话，目录只是确认位）；
  后端 listSessions 改 session_summaries 轻量摘要（history_sessions 表单查询）。
- 活体验证（21-trajectory-fixed.png）：状态行空、中断行消失；轨迹 tab 渲染真实会话内容，
  垃圾话消失。
- 发布：v0.2.5（build 17）tag＋release＋四资产；应用重装自 0.2.5 staging，
  版本目录 abbe3470，服务 pid 2283。
