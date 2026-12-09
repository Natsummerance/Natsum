/* gloom-workflow
description: 两位角色分两阶段独立审阅，发布最终 Markdown
whenToUse: 需要起草和复核简短说明时
args:
  topic:
    type: string
    default: "项目说明"
*/
artifact.table("actors", { title: "角色进度", columns: [{ field: "role", label: "角色" }, { field: "state", label: "进度" }] });
phase("起草");
const writer = agent("起草", "Give a short first draft.");
const reviewer = agent("复核", "Review the provided draft and return the edited text.");
const draft = await writer.ask("Draft a short note about " + String(args.topic));
report({ role: "起草", state: "已提交草稿" }, "actors");
phase("复核");
const result = await reviewer.ask("Review this draft: " + draft);
report({ role: "复核", state: "已完成" }, "actors");
await artifact.markdown("review", result, { title: "复核结果" });
return result;
