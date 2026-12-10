# Natsum Gloom 原前端导入

本目录复制 Gloom 当前工作树中的 Web、UI 和 Desktop 源码及其工作区依赖；尚未与 Natsum 后端或 Dumps 融合。完整来源和快照核对记录见 `NATSUM-SOURCE-IMPORT.json`。

`packages/services`、`packages/server`、desktop 宿主等仅为原前端依赖和后续接口拆分保留，尚未作为 Natsum 后端接入。原项目命令可能启动旧服务器、运行安装或下载，未经核查请勿直接运行；尤其根目录 `dev:web` 包含旧 server。Web 原开发代理和 OAuth 端点仍需替换或停用。

后续需将浏览器和桌面层接入 Natsum 的统一服务接口，逐项实现模型、思考强度、任务、工作流与状态事件；原生服务未适配前不能将空服务当作可用功能。需核查所有构建期资源及锁文件，配置独立依赖后进行构建与交互测试。
