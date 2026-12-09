# 来源与适配

`original/text/TextBody.tsx` 和 `original/TextPreview.module.css` 直接复制自 Dumps `packages/client/ui-sidebar-documentpreview/src/client/` 当前工作树。`original/text/lines.ts` 保留全部运行时代码，只有 `TextPage` 的 type-only 导入改指本地 adapter 合约；`original/document/contract.ts` 是 Natsum 为当前文本主体提供的输入类型，不声称复现 Dumps 插件系统。MIT 许可见 `DUMPS-LICENSE.txt`。

本组件只展示宿主提供的实际文件页，不自行读取文件。宿主未配置时显示未接入，不生成示例内容；分页、自动刷新、读取权限和其他文档格式需真实服务和完整插件后续接入。
