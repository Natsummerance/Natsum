import { useState } from "react";
import type { GloomElicitationRequest, GloomPermissionOption, GloomPermissionRequest } from "@gloom/shared";
import { ElicitationDialog } from "@/ElicitationDialog.js";
import { PermissionDialog } from "@/PermissionDialog.js";
import { toast } from "@/components/ui/toast.js";
import type {
  LocalApprovalRequest,
  LocalConversation,
  LocalQuestionRequest,
  LocalSnapshot,
} from "@/v4/NatsumConversation.js";

/**
 * Natsum 本地会话的阻塞交互 dock。
 *
 * 原生 Gloom 把 permission/userInput 交互经 V4InteractionDialogs 渲染在时间线底部
 * dock（PermissionDialog / ElicitationDialog 都是内嵌卡片而非模态弹窗）；Natsum 的
 * 宿主投影没有 gloom snapshot，这里用同一对原生组件消费 LocalSnapshot 的
 * approval/question，应答经 LocalConversation.respondApproval/respondQuestion
 * 接通后端 /v1/natsum/approval 与 /v1/natsum/question。
 */

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 后端 approval 帧 → 原生 PermissionDialog 可消费的 GloomPermissionRequest。
 *  detail 是 agents.py write_approval_detail/MCP detail 的结构化载荷：
 *  input 走 readRawToolCallInput，content/changes 走原生 edit 差异块，reason 走 mcp 块。
 *  原生内核（pi/dsh）的 /native/approval 只带 preview 文本：可解析为 JSON 时作为入参，
 *  否则整段 preview 作为纯文本入参，确认窗仍有可读内容。 */
export function natsumApprovalRequest(item: LocalApprovalRequest, sessionId: string): GloomPermissionRequest {
  const detail = isRecord(item.detail) ? item.detail : {};
  const toolName = typeof detail.toolName === "string" && detail.toolName ? detail.toolName : item.name;
  const raw: Record<string, unknown> = { toolName };
  if (detail.input !== undefined) raw.input = detail.input;
  else if (typeof item.preview === "string" && item.preview) {
    try {
      const parsed: unknown = JSON.parse(item.preview);
      raw.input = isRecord(parsed) ? parsed : item.preview;
    } catch {
      raw.input = item.preview;
    }
  }
  if (detail.content !== undefined) raw.content = detail.content;
  if (detail.changes !== undefined) raw.changes = detail.changes;
  if (typeof detail.reason === "string") raw.reason = detail.reason;
  return {
    type: "permission_request",
    taskId: sessionId,
    traceId: sessionId,
    requestId: item.id,
    description: item.summary,
    kind: toolName,
    title: toolName,
    // 原生 Deny 反馈输入；后端把反馈透传给模型，而不是让它盲目重试。
    freeText: true,
    options: [
      { optionId: "allowOnce", kind: "allowOnce", name: "允许一次", response: { decision: "allow" } },
      { optionId: "deny", kind: "deny", name: "拒绝", response: { decision: "deny" } },
    ],
    raw,
  };
}

/** 后端 question 帧 → 原生 ElicitationDialog 可消费的 GloomElicitationRequest。
 *  选项 value 即后端选项 id；header 原生为短标签，Natsum 提问没有该字段，留空不伪造。 */
export function natsumQuestionRequest(item: LocalQuestionRequest, sessionId: string): GloomElicitationRequest {
  const questions = item.questions.map((question) => ({
    question: question.question,
    header: "",
    options: (question.options ?? []).map((option) => ({
      value: option.id,
      label: option.label,
      ...(option.description ? { description: option.description } : {}),
    })),
    ...(question.multiple ? { multiSelect: true } : {}),
  }));
  return {
    type: "elicitation_request",
    taskId: sessionId,
    traceId: sessionId,
    requestId: item.id,
    message: item.questions[0]?.question ?? "",
    options: questions[0]?.options ?? [],
    ...(questions[0]?.multiSelect ? { multiSelect: true } : {}),
    questions,
  };
}

/** ElicitationDialog 的 accept content → 后端 answers（按问题 id 键控）。
 *  answer_<index> 是逐题答案（单选 string / 多选 string[]）；未答题且无选项的
 *  按空自由文本处理，有选项未选时返回 null 让后端提示补选。 */
function elicitationAnswers(
  item: LocalQuestionRequest,
  content: Record<string, unknown> | undefined,
): Record<string, string | string[]> | null {
  const answers: Record<string, string | string[]> = {};
  for (const [index, question] of item.questions.entries()) {
    const value = content?.[`answer_${index}`];
    if (value === undefined) {
      if ((question.options?.length ?? 0) === 0) answers[question.id] = "";
      else return null;
    } else if (Array.isArray(value)) {
      const values = value.filter((entry): entry is string => typeof entry === "string");
      if (values.length !== value.length) return null;
      answers[question.id] = values;
    } else if (typeof value === "string") {
      answers[question.id] = value;
    } else {
      return null;
    }
  }
  return answers;
}

function NatsumApprovalDock({
  item,
  controller,
  sessionId,
  workspacePath,
}: {
  item: LocalApprovalRequest;
  controller: LocalConversation;
  sessionId: string;
  workspacePath: string;
}) {
  const [responding, setResponding] = useState(false);
  const [responseError, setResponseError] = useState<string | undefined>();
  const request = natsumApprovalRequest(item, sessionId);
  return (
    <PermissionDialog
      request={request}
      workspacePath={workspacePath}
      responding={responding}
      responseError={responseError}
      onRespond={(_requestId, option: GloomPermissionOption, feedback) => {
        if (responding || !controller.respondApproval) return;
        setResponding(true);
        setResponseError(undefined);
        // 拒绝时的反馈随应答透传；后端只认 allow/deny 裁决，反馈进模型可见的拒绝原因。
        void controller
          .respondApproval(item.requestId, item.id, /^allow/i.test(option.kind), feedback?.trim() || undefined)
          .catch((error: unknown) => {
            setResponseError(error instanceof Error ? error.message : "未确认本次操作");
            setResponding(false);
          });
      }}
    />
  );
}

function NatsumQuestionDock({
  item,
  controller,
  sessionId,
}: {
  item: LocalQuestionRequest;
  controller: LocalConversation;
  sessionId: string;
}) {
  const [responding, setResponding] = useState(false);
  const request = natsumQuestionRequest(item, sessionId);
  return (
    <ElicitationDialog
      request={request}
      onRespond={(_requestId, action, content) => {
        if (responding || !controller.respondQuestion) return;
        setResponding(true);
        const failure = "未能提交回答";
        const settle = (run: Promise<void>) =>
          run
            .catch((error: unknown) => {
              // 应答失败时提问仍在投影中，卡片保留；错误用 toast 表达，用户可直接重试。
              toast(error instanceof Error ? error.message : failure);
              setResponding(false);
            });
        if (action !== "accept") {
          void settle(controller.respondQuestion(item.requestId, item.id, {}, true));
          return;
        }
        const answers = elicitationAnswers(item, content);
        if (!answers) {
          setResponding(false);
          toast("请回答每个问题后再提交");
          return;
        }
        void settle(controller.respondQuestion(item.requestId, item.id, answers));
      }}
    />
  );
}

export function NatsumInteractionDock({
  controller,
  state,
  workspacePath,
}: {
  controller: LocalConversation;
  state: LocalSnapshot;
  workspacePath: string;
}) {
  // 提问优先于权限：与旧 CurrentApproval 的呈现顺序一致；按请求 id 重建以隔离应答状态。
  const question = state.question;
  if (question) {
    return <NatsumQuestionDock key={question.id} item={question} controller={controller} sessionId={state.sessionId} />;
  }
  const approval = state.approval;
  if (approval) {
    return (
      <NatsumApprovalDock
        key={approval.id}
        item={approval}
        controller={controller}
        sessionId={state.sessionId}
        workspacePath={workspacePath}
      />
    );
  }
  return null;
}