# 本地免登录与 DeekSuck 账号

Natsum 在本机直接进入 Gloom 工作台，跳过 Gloom OAuth 恢复、远程供应商迁移与首次登录引导。左下角显示本机工作区。用户可以选择关联 DeekSuck，关联不会赋予模型额外工具、文件权限或远程访问权。

## 接口与身份

- 账号表单来自本机 `projects/deeksuck/web/app.js`，适配副本在 `frontend/gloom-app/packages/web/src/deeksuck/`。由 Gloom Dialog 承载登录和邀请码注册。
- 只有用户主动登录、注册、关联已有会话或退出时，浏览器才调用同源的 `/natsum-files/v1/natsum/auth/`。服务端只连接配置的回环端口，对接原站的 `/api/session`、`/api/login`、`/api/register` 和 `/api/logout`。
- 登录或关联时由网站重新验证身份。服务端将本地关联保存在内存，浏览器使用独立的 HttpOnly、SameSite=Strict 会话 Cookie。关联存在期间退出也会结束对应的网站会话。注册超时需先确认结果，不会自动重发。
- Natsum 的工作区、对话历史和模型请求都留在本机。服务重启后需要重新关联。使用 `--no-account` 可关闭账号入口。

## 验证

浏览器检查覆盖默认直接进入、登录表单和邀请码表单，期间账号请求为零。账号接口测试使用隔离的本机模拟站点，包括成功与失效分支。未使用个人凭据，未新增真实账号，实际网站的登录和退出尚未验收。此回环服务未设计远程多用户鉴权，请勿对外暴露。
