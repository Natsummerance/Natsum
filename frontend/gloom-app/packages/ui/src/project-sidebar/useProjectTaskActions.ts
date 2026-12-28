import { useCallback, useContext, useMemo } from "react";
import {
  mutateProjectTask,
  permanentlyDeleteProjectTask,
  previewProjectTaskDeletion,
  type ProjectTaskMutation,
} from "@/project-sidebar/task-mutation.js";
import type { ProjectTask } from "@/project-sidebar/contract.js";
import { ProjectTaskListContext } from "@/project-sidebar/ProjectTaskListContext.js";
import { useBaseWorkspaceServices } from "@/hooks/useWorkspaceServices.js";
import { useResolvedRemoteWorkspaceSessionId } from "@/hooks/useResolvedRemoteWorkspaceSessionId.js";
import { useGloomSessionStore } from "@/store/gloomSessionStore.js";
import { useGloomIntl } from "@/i18n/IntlProvider.js";
import { useConfirmDialog } from "@/hooks/useConfirmDialog.js";
import { createCommandEnvelope } from "@/v4/commandFactory.js";
import { formatManagedWorktreeError } from "@/managed-worktrees/index.js";
import { toast } from "@/components/ui/toast.js";
import { logger } from "@/logger.js";

type WorkspaceServices = ReturnType<typeof useBaseWorkspaceServices>;
type ManagedWorktreeService = NonNullable<WorkspaceServices["managedWorktreeService"]>;
type ForkBoundary = {
  target: { rowId: number; entityId: string };
  baseRevision: number;
  baseLogEpoch: string;
};

/** UI 命令适配：复用原 Host 入口，成功后仅处理本窗口展示，不保存会话事实。 */
export function useProjectTaskActions(task: ProjectTask, refresh: () => Promise<void>) {
  const {
    gloomTaskService: service,
    windowControllerService: controller,
    gloomAgentService: agentService,
    managedWorktreeService,
  } = useBaseWorkspaceServices();
  const { onPin } = useContext(ProjectTaskListContext);
  const removeTaskState = useGloomSessionStore((state) => state.removeTaskState);
  const confirm = useConfirmDialog();
  const { intl } = useGloomIntl();
  const remoteSessionId = useResolvedRemoteWorkspaceSessionId(
    task.workspacePath,
    undefined,
    task.workspaceIdentity,
  );
  const target = useMemo(
    () => ({
      workspacePath: task.workspacePath,
      workspaceIdentity: task.workspaceIdentity,
      taskId: task.taskId,
    }),
    [task.workspacePath, task.workspaceIdentity, task.taskId],
  );
  const mutate = useCallback(
    (mutation: ProjectTaskMutation) =>
      mutateProjectTask({ service, controller }, target, mutation, remoteSessionId),
    [service, controller, target, remoteSessionId],
  );
  const report = useCallback(
    (kind: string, error: unknown) => {
      logger.error("[project-sidebar] 任务操作失败", { ...target, kind, error });
      toast(intl.formatMessage({ id: `taskList.${kind}Failed` }));
    },
    [intl, target],
  );
  const rename = useCallback(
    async (_id: string, title: string) => {
      const result = await mutate({ kind: "rename", title });
      await refresh();
      return result ?? null;
    },
    [mutate, refresh],
  );
  const pin = useCallback(
    async (_id: string, pinned: boolean) => {
      try {
        const commit = async () => {
          const result = await mutate({ kind: "pin", pinned });
          await refresh();
          return result ?? null;
        };
        if (onPin) {
          await onPin(task, pinned, commit);
          return null;
        }
        return await commit();
      } catch (error) {
        report("pin", error);
        return null;
      }
    },
    [mutate, refresh, onPin, task, report],
  );
  const archive = useCallback(async () => {
    try {
      const result = await mutate({ kind: "archive", archived: !task.archived });
      // 重构漏掉了归档后的 UI 清理，导致侧栏消失而主区继续显示；与 Header 保持同一语义。
      if (!task.archived) removeTaskState(task.workspacePath, task.taskId, task.workspaceIdentity);
      await refresh();
      return result ?? null;
    } catch (error) {
      report("archive", error);
      return null;
    }
  }, [mutate, refresh, task, removeTaskState, report]);
  const unread = useCallback(
    async (_id: string, value: boolean) => {
      try {
        const result = await mutate(
          value ? { kind: "mark-unread" } : { kind: "mark-read", expectedUnreadAt: task.unreadAt },
        );
        await refresh();
        return result ?? null;
      } catch (error) {
        report("markAsUnread", error);
        return null;
      }
    },
    [mutate, refresh, task.unreadAt, report],
  );

  // ── 三点菜单：删除会话 ────────────────────────────────────────────────
  // 确认流程走既有 preview→execute 链：tasks.previewArchivedTaskDeletion →
  // agent.previewSessionDeletion（revision/turnCount 事实），用户确认后
  // tasks.permanentlyDeleteArchivedTask → agent.executeSessionDeletion →
  // history purge（expectedTurnCount/expectedUpdatedAt CAS）。RUN_CONFLICT /
  // REVISION_CONFLICT 等后端原生消息直接 toast，不静默。
  const deleteReasonLabel = useCallback(
    (reason?: string) => {
      const known = ["running", "in-use", "not-found", "not-archived", "unavailable", "changed"];
      if (reason === "RUN_CONFLICT") return intl.formatMessage({ id: "archives.reason.running" });
      if (reason === "REVISION_CONFLICT") return intl.formatMessage({ id: "archives.reason.changed" });
      if (reason && known.includes(reason))
        return intl.formatMessage({ id: `archives.reason.${reason}` });
      return reason?.trim() || intl.formatMessage({ id: "taskList.deleteSessionFailed" });
    },
    [intl],
  );
  const remove = useCallback(
    async (_taskId: string) => {
      // 直接调用当前页面的 tasks 会把另一项目的会话送往错误工作区。预检、
      // 归档和删除都应由同一窗口控制器按行的完整地址处理。
      const ports = { service, controller };
      const readPreview = () => previewProjectTaskDeletion(ports, target, remoteSessionId);
      try {
        let preview = await readPreview();
        if (preview.sessionId !== target.taskId) throw new Error(deleteReasonLabel("changed"));
        const needsArchive = preview.blockedReason === "not-archived";
        if (preview.blockedReason && !needsArchive) {
          toast(deleteReasonLabel(preview.blockedReason));
          return;
        }
        const title = task.title || task.taskId;
        const description =
          intl.formatMessage(
            { id: "taskList.deleteSessionDescription" },
            { title, files: String(preview.deletedFiles) },
          ) +
          (preview.forks.length
            ? " " +
              intl.formatMessage(
                { id: "taskList.deleteSessionForks" },
                { count: String(preview.forks.length) },
              )
            : "");
        const confirmed = await confirm({
          intent: "task-row-delete-session",
          title: intl.formatMessage({ id: "taskList.deleteSessionTitle" }),
          description,
          confirmLabel: intl.formatMessage({ id: "common.delete" }),
          confirmVariant: "destructive",
        });
        if (!confirmed) return;
        if (needsArchive) {
          // 取消不能把会话留在归档里。确认后先校验用户看到的版本，再归档并
          // 换用新 revision。归档影响版本，但不能扩大用户已确认的删除范围。
          const current = await readPreview();
          if (current.sessionId !== target.taskId || current.revision !== preview.revision ||
              current.blockedReason !== "not-archived") {
            throw new Error(deleteReasonLabel("changed"));
          }
          await mutate({ kind: "archive", archived: true });
          const archived = await readPreview();
          if (archived.blockedReason) throw new Error(deleteReasonLabel(archived.blockedReason));
          if (archived.sessionId !== target.taskId || archived.deletedFiles !== preview.deletedFiles ||
              JSON.stringify(archived.sessionIds) !== JSON.stringify(preview.sessionIds) ||
              JSON.stringify(archived.forks) !== JSON.stringify(preview.forks)) {
            throw new Error(deleteReasonLabel("changed"));
          }
          preview = archived;
        }
        const result = await permanentlyDeleteProjectTask(
          ports, target, preview.revision, crypto.randomUUID(), remoteSessionId,
        );
        if (result.status === "deleted") {
          removeTaskState(task.workspacePath, task.taskId, task.workspaceIdentity);
          await refresh();
          return;
        }
        toast(deleteReasonLabel(result.reason));
        await refresh().catch(() => {});
      } catch (error) {
        logger.error("[project-sidebar] 删除会话失败", { ...target, error });
        toast(
          error instanceof Error && error.message
            ? error.message
            : intl.formatMessage({ id: "taskList.deleteSessionFailed" }),
        );
        await refresh().catch(() => {});
      }
    },
    [
      service,
      controller,
      remoteSessionId,
      mutate,
      confirm,
      intl,
      refresh,
      task,
      removeTaskState,
      target,
      deleteReasonLabel,
    ],
  );

  // ── 三点菜单：分支会话（forkAssistant）────────────────────────────────
  // forkAssistant 是 row-target CAS 命令：target/baseRevision/baseLogEpoch 必须
  // 来自真实投影。原生行优先（conversationRowsRangeV4 的 canFork 行 + CLI 实际
  // revision/logEpoch，与 app-control resolveAppForkBoundary 同源）；非 zcode
  // 目标回落投影读数，随后由 worktree port 的 fork_worktree 按 executor 返回
  // 409 native_worktree_fork_adapter_incomplete，创建记录失败时原样 toast。
  const forkBoundary = useCallback(
    async (
      agent: WorkspaceServices["gloomAgentService"],
      sessionTarget: { workspacePath: string; workspaceIdentity?: string; sessionId: string },
    ): Promise<ForkBoundary | null> => {
      try {
        const page = await agent.conversationRowsRangeV4({ ...sessionTarget, limit: 200 });
        const row = [...page.rows]
          .reverse()
          .find(
            (item) =>
              item.kind === "assistantText" &&
              item.actions?.canFork === true &&
              Boolean(item.entityId),
          );
        if (row?.entityId)
          return {
            target: { rowId: row.rowId, entityId: row.entityId },
            baseRevision: page.atRevision,
            baseLogEpoch: page.atLogEpoch,
          };
      } catch (error) {
        logger.debug("[project-sidebar] 原生行预检不可用，回落投影读数", {
          taskId: task.taskId,
          error,
        });
      }
      const messages = await agent.readSessionMessages({ ...sessionTarget, limit: 200 });
      const last = [...messages].reverse().find((message) => message.info.role === "assistant");
      if (!last) return null;
      const snapshot = await agent.readSession(sessionTarget);
      let baseLogEpoch = "0";
      try {
        baseLogEpoch = (await agent.getWorkspaceRuntimeIdentity(sessionTarget)).identity;
      } catch {
        // 非 zcode 投影没有独立 logEpoch；fork_worktree 的 executor 门禁会先返回 409。
      }
      return {
        target: { rowId: 0, entityId: last.info.messageId },
        baseRevision: snapshot.runtime.stateRevision,
        baseLogEpoch,
      };
    },
    [task.taskId],
  );
  const watchCreation = useCallback(
    (creationId: string, worktrees: ManagedWorktreeService) => {
      let disposed = false;
      let changes: { dispose(): void } | undefined;
      let settle: { dispose(): void } | undefined;
      const dispose = () => {
        if (disposed) return;
        disposed = true;
        clearTimeout(timer);
        changes?.dispose();
        settle?.dispose();
      };
      const timer = setTimeout(dispose, 300000);
      changes = worktrees.onDidChangeCreations?.((next) => {
        const creation = next.find((item) => item.id === creationId);
        if (!creation) {
          dispose();
          return;
        }
        if (creation.phase === "failed") {
          // 409/原生失败：Host 原始消息（error.detail）直接呈现，而非静默或泛化文案。
          toast(
            creation.error?.detail?.trim() ||
              formatManagedWorktreeError(intl, creation.error?.code ?? "session-failed"),
          );
          dispose();
        }
      });
      settle = worktrees.onDidSettleCreation?.((settlement) => {
        if (settlement.creationId !== creationId) return;
        if (settlement.outcome === "session-started") void refresh();
        dispose();
      });
    },
    [intl, refresh],
  );
  const fork = useCallback(
    async (_taskId: string) => {
      const worktrees = managedWorktreeService;
      if (!worktrees) {
        toast(intl.formatMessage({ id: "taskList.forkSessionFailed" }));
        return;
      }
      const sessionTarget = {
        workspacePath: task.workspacePath,
        ...(task.workspaceIdentity ? { workspaceIdentity: task.workspaceIdentity } : {}),
        sessionId: task.taskId,
      };
      try {
        const boundary = await forkBoundary(agentService, sessionTarget);
        if (!boundary) {
          toast(intl.formatMessage({ id: "taskList.fork.noAssistant" }));
          return;
        }
        const envelope = createCommandEnvelope({
          type: "forkAssistant",
          sessionId: task.taskId,
          payload: { target: boundary.target },
          baseRevision: boundary.baseRevision,
          baseLogEpoch: boundary.baseLogEpoch,
        });
        const result = await worktrees.forkToWorktree({
          workspacePath: task.workspacePath,
          ...(task.workspaceIdentity ? { workspaceIdentity: task.workspaceIdentity } : {}),
          envelope,
        });
        if (!result.ok) {
          toast(formatManagedWorktreeError(intl, result.error.code));
          return;
        }
        toast(intl.formatMessage({ id: "taskList.forkSessionStarted" }));
        watchCreation(result.creationId, worktrees);
      } catch (error) {
        logger.error("[project-sidebar] 分支会话失败", { ...target, error });
        toast(
          error instanceof Error && error.message
            ? error.message
            : intl.formatMessage({ id: "taskList.forkSessionFailed" }),
        );
      }
    },
    [managedWorktreeService, agentService, intl, task, target, forkBoundary, watchCreation],
  );

  return { remoteSessionId, rename, pin, archive, unread, remove, fork };
}
