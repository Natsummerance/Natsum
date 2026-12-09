# Natsum 前端服务协议边界

本目录提供无依赖的客户端协议骨架，不启动进程、不发现 URL、不连接任何已有服务。调用者必须显式注入 Natsum transport 和具体字段转换；本目录没有实现文件、终端、会话、审批、任务或 workflow 的后端，也没有将其接入 Gloom 或 Dumps UI。

- `createNatsumClient(transport)`：统一转交 operation、请求、取消信号和可选上行流；不自动重试、重连、回放或推断任务状态。`src/index.d.ts` 的事件和能力字段对齐项目 `design/contract.ts` 的 v0 草案；它们不是已实现的服务器 API。
- `createGloomFileAdapter(client, codecs)`：建立 **部分** Gloom `IFileService` 外观，方法名称来自 Gloom `packages/services/src/file/file.ts`。只有显式注册的函数存在；每个 codec 必须把 Gloom 参数转换为选定 operation 的请求并将结果还原为原方法类型。尚未实现其他 Gloom 服务，也未建立类型级完整 `IFileService` 兼容。
- `createDumpsRpcAdapter(client, routes)`：提供 Dumps `packages/client/connection/src/rpc.ts` 中的 `ClientConnectionRpc.call/open` 形状；显式 `NatsumProtocolError` 转换为 `{ok:false,error:{code,message,details}}`，成功转换为 `{ok:true,value}`，取消、传输和 codec 的普通异常向调用方抛出，符合原浏览器 RPC 对传输失败的行为。open 返回 async iterable。每条 route 必须同时声明 request 和 response 转换，未注册返回 unsupported。`open` 的每项经过 response 转换，并原样向 transport 转交 `signal`/`uplink`。这不实现 `/api/remote.mux` 的 WebSocket 协议、登录、插件初始化或 Cordis 挂载。

调用者必须核对 wire schema、session/workspace/权限作用域、二进制、取消、stream 握手、流错误、断线与恢复，并对具体映射做契约与端到端测试。`AbortSignal` 传给 transport；是否中止远端任务由 transport 和后端确认，不能把本地 abort 视作任务已取消。Gloom 文件服务的原方法不接收 signal，因此这一局部 facade 不假设取消能力。

测试：在此目录运行 `node --test test/*.test.mjs`。测试使用内存里的显式 transport，不访问网络、现有用户服务或私人数据。
