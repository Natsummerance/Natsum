# Natsum 本地服务

这是独立的 Python 标准库服务，实现授权工作区的目录读取、文本预览，以及可选的本机 oMLX 和 DeekSuck 桥。模型请求可直连或经项目内的独立 Harness 转发。直接运行本模块时，模型与账号桥默认关闭。启动必须由操作者显式指定工作区和前端 Origin，没有默认用户目录或自动扫描。

```sh
python3 service.py --workspace /path/to/authorized/workspace \
  --origin http://127.0.0.1:5188 --port 0
```

服务只监听 `127.0.0.1`；`--port 0` 让操作系统分配临时端口，启动后第一行 JSON 给出实际 `host`、`port`、经解析的 `workspace` 和信任的 `origin`。用 `Ctrl-C` 正常停止。模型和账号桥需显式启用；完整的免 Vite 常驻运行方式见下方。

工作区读取使用 JSON POST 接口。`/v1/workspace/info` 返回已授权根目录；`/v1/files/readdir` 和 `/v1/files/read-text` 分别读取目录和文本。它们必须带**精确**的 `Origin` 和服务自身的 `Host`；缺失 Origin、其他 Origin、其他 Host、非 JSON、跨站预检使用其他方法或请求头均被拒绝，不读取文件。没有允许凭证的 CORS。下面的 `PORT` 需替换成启动输出值，路径可为相对工作区路径，或返回结果中工作区内的绝对路径：

```sh
curl -X POST http://127.0.0.1:PORT/v1/files/readdir \
  -H 'Origin: http://127.0.0.1:5188' -H 'Content-Type: application/json' \
  -d '{"path":".","includeHidden":false}'
curl -X POST http://127.0.0.1:PORT/v1/files/read-text \
  -H 'Origin: http://127.0.0.1:5188' -H 'Content-Type: application/json' \
  -d '{"path":"README.md","offset":0,"length":4096}'
```

成功形如 `{"value": ...}`；失败形如 `{"error":{"code":"...","message":"..."}}` 并使用非 2xx 状态。目录结果字段对应 Gloom 的 `FileEntry`：`name`、`path`、`type`、`isSymbolicLink`；隐藏文件默认不列出，设置 `includeHidden: true` 才显示，目录最多 20,000 项，超限报错而非悄悄截断。文本字段对应 `FileTextSlice`：`path`、`content`、`offset`、`bytesRead`、`totalBytes`、`truncated`、`isBinary`。默认读 128 KiB，上限 512 KiB，二进制内容不作为文本返回。长度/偏移要求整数且分别大于零/非负；相较 Gloom 原实现对异常数值的宽松截断，这里选择明确拒绝。UTF-8 切片按字节偏移，非法或截断字节替换为 `�`。

## 安全边界

- 工作区根目录在启动时解析一次，服务持有其目录描述符；路径不能含 `..`，绝对路径必须位于该根内。逐层基于目录描述符使用 `O_NOFOLLOW` 打开，符号链接和特殊文件不列出、不打开，包括指向工作区内部的符号链接。文件接口只提供读取。独立终端接口仅在 macOS 内嵌页面模式启用，需用户新建终端，详见下文。
- Origin 是浏览器跨站隔离，不是用户身份认证：持有同一个本机用户权限的非浏览器进程可以伪造 Origin 与 Host，或直接访问同用户可读文件。该服务不得视为防御本机恶意程序的权限沙箱。信任的前端自身被攻陷时，其脚本也能读取被授权的工作区；请仅将受信任的本地入口配置为 Origin。
- 文件读取是普通本机文件操作，不提供文件快照保证；读取时文件可能被其他进程改写或目录被移动。当前未做跨平台通用沙箱、并发压力测试或文件变更监测。
- 可选 DeekSuck 桥只对指定的本机 127.0.0.1 端口转发固定账号接口，不以 Host/Origin 代表登录。禁止把这一免登录本机服务直接暴露给远端用户。

## 交互与会话

日常启动用项目根的 `python3 scripts/run_local.py --workspace examples/workspace`。页面调用同源 `/natsum-files/v1/natsum/` 下的 JSON POST 接口。

| 接口 | 行为 |
| --- | --- |
| `history` | 按工作区列出、搜索、载入或追加会话，追加时校验预期轮次 |
| `settings` | 读取或按版本写入设置、插件开关和模型任务路由，冲突返回 409 |
| `modes` | 每会话计划、目标与 Dumps 三级权限。新会话使用工作区默认权限，初始为仅可查看 |
| `workflow` | Gloom 定义 inspect、start、poll、resolve、reject、cancel。启动时注入服务器持有的目录和当前会话权限 |
| `mcp` | 在工作区内查询、启用、刷新或关闭指定的 MCP 服务，需要 X-Natsum-Intent |
| `approval` | 按 requestId 和一次性审批 id 确认或拒绝当前写入或 MCP 调用 |
| `forge`、`search-files` | 工作区内 Git 差异、状态、提交和文件名检索 |
| `terminal` | 需同源及 X-Natsum-Intent，启动隔离 PTY 后串行轮询、输入、调整大小、关闭 |
| `chat` | 根据模型、任务、档位与手动选择决定执行器，返回 NDJSON 和 X-Natsum-Executor、X-Natsum-Task |
| `chat/cancel` | 请求关闭上游连接，并停止属于该请求的子进程 |

终端使用 macOS 系统沙盒和受限 Bash，允许读取当前目录与系统运行库，只启用少量查看命令。没有网络和项目写权限。最多四个会话，页面失联后约一分钟回收。此终端由用户手动操作，模型无法发起终端请求。Dumps Shell 工具超时与输出设置属于代理工具偏好，和此交互终端分开。请勿在终端输入凭据。

## 可选本地模型桥

启动命令显式添加 `--enable-omlx` 才提供模型 API。默认连接 `127.0.0.1:8000`，可用 `--omlx-port` 更改本机端口；`--omlx-settings` 默认 `~/AI/state/omlx/settings.json`，认证值仅由服务进程按需读取，绝不返回浏览器或写日志。`--model-catalog` 和 `--model-policy` 默认引用本机工作区 `configs/llm-catalog.json`、`configs/llm-client-policy.json`，均只读。列表仅包含清单中配置且由 oMLX 实时发布的模型；驻留状态从 oMLX 管理接口实时读取。

- `POST /v1/natsum/models` 接收 `{}`，返回 `{"value":{"models":[...]}}`。每项有原生 `id`、`name`、`provider`、`loaded`、`loading`、`efforts`、`defaultEffort`，以及已知时的 `contextWindow`、`maxOutputTokens` 和白名单 `acceleration` 配置。用户策略 Max 仅在清单明确映射时表示原生 `xhigh`。引擎版本无法由当前接口核实时为 `null`；不返回模型或草稿路径。`tools: "unknown"` 和 `toolExecution: false` 只描述裸模型 HTTP 桥。工作区的实际工具能力由 workspace/info.agentTools 声明，带 sessionId 和 modeRevision 的工作台请求才进入统一工具循环。
- `POST /v1/natsum/chat` 接收 `{"model":"原生模型 ID","effort":"xhigh","messages":[{"role":"user","content":"文本"}],"requestId":"唯一 ID"}`，可选 `maxOutputTokens` 但不能超过已知配置。仅接受 system/user/assistant 文本。返回 NDJSON：`kind: "reasoning" | "text"` 携 `text`，`kind: "usage"` 携上游原始 `usage`，`kind: "error"` 携 `message`；仅上游 `[DONE]` 后返回 `kind: "done"`，断流不伪造完成。
- `POST /v1/natsum/chat/cancel` 接收 `{"requestId":"唯一 ID"}`，返回 `accepted: true, confirmed: false`，表示已请求关闭上游连接，并不证明计算已停止；客户端应先请求取消再关闭接收流。仅断开客户端时，服务通常在下次写入才发现。重复 requestId 在当前服务进程内拒绝；重启后记录不持久化。

发送前检查模型当前驻留，未驻留则拒绝，不主动调用加载或释放 API。但 oMLX 的普通 chat 接口没有原子的“只使用驻留模型”参数：若其他进程恰在检查后卸载，上游仍可能自动加载，其默认回退机制也受上游设置影响。应在模型保持驻留时使用，不能把前置检查称为完整内存保护。仅启动和查询列表不执行推理；启用历史时，页面会将完成的轮次和工具记录写入当前工作区的私有 SQLite 数据库。模型桥不会另外记录消息正文，但会发送给本机 oMLX，Natsum 不控制上游日志或缓存。

## 可选 DeekSuck 账号桥

本地默认免登录。仅显式添加 `--enable-deeksuck` 才启用账号桥；`--deeksuck-port` 默认 8800，只连接固定的 `127.0.0.1` 和以下已知路径，不接受任意 URL。界面应只在用户主动点击后调用，不在启动时自动读取或关联浏览器已有的站点 cookie。

账号接口均为同源 POST JSON，除精确 Host/Origin 外必须带 `X-Natsum-Intent: 1`；它与强制 Origin、禁止非 JSON 和跨站预检约束一起阻止浏览器跨站提交。账号必须由固定本机 DeekSuck 服务验证，Host/Origin 不代表身份。浏览器只能收到 Natsum 独立的 HttpOnly、SameSite=Strict 关联 cookie；上游 DeekSuck cookie 和 CSRF 仅在服务内存，账号密码仅在登录/注册请求内转发，均不写日志、不返回 JSON、不持久化。Natsum 重启后关联失效，不影响本地免登录使用。

- `/v1/natsum/auth/session` 接 `{}`；用户主动点击时，可使用浏览器同主机已有的 `deeksuck_session` 向固定站点 `/api/session` 验证并建立独立关联，或验证已有 Natsum 关联。返回 `{authenticated:false}` 或 `{authenticated:true,user:{id,username,role,enabled}}`。
- `/v1/natsum/auth/login` 接 `{username,password}`；通过站点登录并再次验证 session 后返回上述脱敏状态。失败保留非 2xx 和错误码。
- `/v1/natsum/auth/register` 接 `{username,password,invitation_code}`；注册成功仅返回 `{success:true,username}`，不自动登录。上游结果不确定时提示勿重复提交。
- `/v1/natsum/auth/logout` 接 `{}`；它使用服务端保存的站点 CSRF 调用站点 `/api/logout` 并清除 Natsum 关联，**会使相应 DeekSuck 站点会话失效**，界面必须明确提示。失败不报告成功。

上面的值都位于统一的 `{value: ...}` 响应中。同名站点 cookie 只在浏览器与服务实际使用同一主机名时由浏览器附带；`localhost` 与 `127.0.0.1` 的 cookie 不能假定互通。浏览器同源策略不防护本机其他可伪造请求的进程，账号服务也不能视作远程访问网关。

## 本地生产运行

先在现有 `frontend/gloom-app/packages/web` 使用已准备的依赖构建一个新的输出目录；`NATSUM_FILES_EMBEDDED=1` 表示该产物允许同源文件服务，**不会自动启动或连接服务**：

```sh
cd frontend/gloom-app/packages/web
NATSUM_FILES_EMBEDDED=1 ../../node_modules/.bin/vite build \
  --config vite.natsum.config.ts --outDir ../../natsum-web-dist
```

在 Natsum 项目根启动服务，明确指定你授权的目录（以下路径仅是待替换的示例）：

```sh
python3 backend/natsum-service/service.py \
  --workspace /path/to/authorized/workspace \
  --origin http://127.0.0.1:5190 --port 5190 \
  --frontend-dir frontend/gloom-app/natsum-web-dist
```

浏览 `http://127.0.0.1:5190/`，无需登录。在聊天列打开工作区工具，然后切换到右栏的工作区文件，展开实际目录并点击文本文件；预览使用 Dumps 原有 TextBody。大文件只显示已读取的开头并提示截断，二进制文件拒绝作为文本预览。服务和页面同源运行，`--origin` 必须与服务的确切 `127.0.0.1:端口` 一致；静态资源只来自显式给出的前端产物目录。单靠指定工作区不会监听外网，也不会自动选择其他目录。静态产物不需要 Vite 常驻。停止服务后前端不自动重连，重新启动并刷新页面即可。

开发模式若需要 Vite，在文件服务启动时使用 `--origin http://127.0.0.1:5188`，然后在 `packages/web` 以 `NATSUM_FILES_PORT=服务实际端口 ../../node_modules/.bin/vite --config vite.natsum.config.ts` 启动。开发入口转发前独立检查请求的 Origin、Host、方法和允许路径，转发至固定的 127.0.0.1；没有设置端口时保持断线状态，不配置旧服务代理。该开发代理不用于生产托管。

## 本机 MCP 配置

在工作区的 `.natsum/mcp.json` 中配置已审核的服务，或启动时用 `--mcp-config` 指定文件。保存后在「本机 MCP 服务」中刷新并启用。HTTP 仅使用本机回环地址。例如，服务监听 8765 端口时可使用以下配置。

```json
{
  "mcpServers": {
    "local": { "type": "http", "url": "http://127.0.0.1:8765/mcp", "timeoutMs": 30000 }
  }
}
```

使用 stdio 时，把 `type` 改为 `stdio`，移除 `url`，填写可执行文件绝对路径 `command` 和参数数组 `args`。`tools` 数组可限定原始工具名。参数不应包含密钥。启用前核对命令和参数。展开 SHA-256 可检查正在授权的配置摘要。

## 只使用临时目录的集成测试

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v test_service test_omlx test_deeksuck_auth
```

测试通过真实 loopback HTTP 请求验证文件边界；模型和账号测试只连接合成的本机 HTTP 假服务，验证发现、流、取消、登录、注册、退出和安全边界，不加载模型、不运行真实推理，也不触碰真实账号。测试数据完全位于临时目录。

在 `frontend/gloom-app` 运行 `node --test packages/web/test/natsum-files-browser.test.mjs`，会使用临时工作区分别测试开发入口和本地生产构建的真实浏览器链路、断线、错误 Host 与 Origin。默认使用 macOS 的 Google Chrome，可用 `NATSUM_CHROME` 指定已有 Chromium 可执行文件；测试不访问外网。产物与临时目录在测试结束后清理。

## 代理执行和界面共享

Gloom 主会话和嵌入的 Dumps 插件通过同一会话控制器请求 `chat`。一次发送可产生多个模型步骤；流还会返回 tool、approval、approval_end。在模式变更时拒绝过期的 modeRevision。每步按对应后端协议反馈工具结果，终止、失败和取消分别记入历史。

现有工具涵盖文件列表、文本读取与检索、写入、唯一匹配编辑、新建目录、受限只读命令、并行子代理及已启用的 MCP 工具。写入需是授权根内的常规 UTF-8 文本，单文件最多 512 KiB。差异审批绑定快照，文件变动后无法套用旧的审批。完全权限只对显式授权的工作区与 MCP 生效，独立 MCP 自身权限仍由其服务决定。子代理不能批准父任务的操作。MCP 配置与诊断见 [独立 MCP 模块](../natsum-mcp/)。

工作区默认设置和历史使用同一数据库并按工作区隔离。打开工作区工具面板无需重新连接模型。会话当前权限由服务进程持有，进程重启使用当前默认。Gloom 工作流定义、草稿和最近运行记录按工作区存在浏览器 IndexedDB 中，需要迁移的定义可导出。

## 原生工具调用

Pi 通过原版 runAgentLoop 调度工具和续轮。其他接入的原生执行器通过每轮私有 MCP 连接领取可用工具、取得结果并决定下一次推理。会话级工具注册、模型调用预算、工作区根目录及统一权限审批由 Natsum 提供。私有地址仅在当前进程生命周期有效。详见[最新验收](../../reports/自主工具与插件验收.md)。
