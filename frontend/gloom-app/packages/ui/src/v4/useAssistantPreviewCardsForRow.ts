import { useEffect, useMemo, useState } from "react";
import type {
  AssistantTextRow,
  ConversationRowTarget,
  TurnHeaderRow,
  V4ConversationFileChangesResult,
} from "@gloom/shared/gloom-protocol-v4";
import {
  buildAssistantPreviewCardsFromReferences,
  extractAssistantFileReferences,
  type AssistantPreviewCard,
} from "@/lib/assistantPreviewCards.js";
import { logger } from "@/logger.js";
import { shouldResyncForStaleAuthority } from "@/v4/staleAuthorityRecovery.js";
import type { ConversationFileChangesRequestOptions } from "@/v4/conversationRowContext.js";

interface UseAssistantPreviewCardsForAssistantTextRowParams {
  row?: AssistantTextRow;
  assistantTextRows: readonly AssistantTextRow[];
  latestAssistantTextRow?: AssistantTextRow;
  workspacePath: string;
  workspaceHomePath?: string;
  compactForRemoteControl?: boolean;
  fileChangesTarget: ConversationRowTarget | null;
  fileChanges?: TurnHeaderRow["fileChanges"];
  isRunning: boolean;
  workspaceIdentity?: string;
  workspaceRemoteSessionId?: string;
  sessionId?: string | null;
  fetchFileChanges?: (
    target: ConversationRowTarget,
    options: ConversationFileChangesRequestOptions,
  ) => Promise<V4ConversationFileChangesResult>;
}

interface LoadedChangedPaths {
  key: string;
  paths: readonly string[];
}

interface StaleRetryState {
  key: string;
  attempt: number;
}

const EMPTY_CHANGED_FILE_PATHS: readonly string[] = [];
const STALE_FILE_CHANGES_MAX_RETRIES = 3;
const STALE_FILE_CHANGES_RETRY_BASE_DELAY_MS = 150;

function joinAssistantTurnText(rows: readonly AssistantTextRow[]): string {
  return (
    rows
      // Natsum 的工具前说明属于「已工作」，不能把临时文件误当作最终回答。
      .filter((row) => !row.assistantResponseId?.startsWith(row.turnId + "/tool/"))
      .map((row) => row.text)
      .filter((text) => text.trim().length > 0)
      .join("\n\n")
  );
}

export function useAssistantPreviewCardsForAssistantTextRow({
  row,
  assistantTextRows,
  latestAssistantTextRow,
  workspacePath,
  workspaceHomePath,
  compactForRemoteControl,
  fileChangesTarget,
  fileChanges,
  isRunning,
  workspaceIdentity,
  workspaceRemoteSessionId,
  sessionId,
  fetchFileChanges,
}: UseAssistantPreviewCardsForAssistantTextRowParams): AssistantPreviewCard[] {
  const turnText = useMemo(() => joinAssistantTurnText(assistantTextRows), [assistantTextRows]);
  const fileChangesState = fileChanges?.state;
  const fileChangesVersion = fileChanges?.version;
  const canBuildCards =
    !isRunning &&
    fileChangesState !== "reverted" &&
    row !== undefined &&
    latestAssistantTextRow?.rowId === row.rowId &&
    (row.state === "complete" || row.state === "interrupted");
  const fileReferences = useMemo(
    () =>
      canBuildCards
        ? extractAssistantFileReferences(turnText, workspacePath, {
            homePath: workspaceHomePath,
          })
        : [],
    [canBuildCards, turnText, workspaceHomePath, workspacePath],
  );
  // 有的内核只在工具变更中报告媒体产物；仅在权威轮头有文件记录时补取详情。
  const needsFileChanges =
    (canBuildCards && (fileChanges?.files ?? 0) > 0) ||
    fileReferences.some(
      (reference) =>
        reference.kind === "markdown" ||
        (reference.kind === "html" && compactForRemoteControl !== true),
    );
  const rowId = fileChangesTarget?.rowId;
  const entityId = fileChangesTarget?.entityId;
  const target = useMemo<ConversationRowTarget | null>(
    () => (rowId !== undefined && entityId ? { rowId, entityId } : null),
    [rowId, entityId],
  );
  const requestKey = target
    ? JSON.stringify([
        workspaceIdentity?.trim() || workspacePath,
        workspaceRemoteSessionId,
        sessionId,
        target.rowId,
        target.entityId,
        fileChangesState,
        fileChangesVersion,
        fileChanges?.files,
      ])
    : "";
  const [loadedChangedPaths, setLoadedChangedPaths] = useState<LoadedChangedPaths | null>(null);
  const [staleRetry, setStaleRetry] = useState<StaleRetryState | null>(null);
  const staleRetryAttempt = staleRetry?.key === requestKey ? staleRetry.attempt : 0;

  const hasChangesForRequest = loadedChangedPaths?.key === requestKey;
  useEffect(() => {
    if (hasChangesForRequest || !needsFileChanges || !fetchFileChanges || !target) return;
    // rewind 后 header 的 reverted 状态是权威投影；无需等待详情 RPC，立即抑制 md/html。
    if (fileChangesState === "reverted") return;

    let disposed = false;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    // V4 fileChanges 只接受 turnHeader；assistantText 仅用于正文和卡片锚点。
    void fetchFileChanges(target, {
      cachePolicy: "terminal",
      fileChangesState,
      fileChangesVersion,
    }).then(
      (result) => {
        if (disposed) return;
        setLoadedChangedPaths({
          key: requestKey,
          paths:
            result.state === "reverted"
              ? []
              : result.items
                  .filter((item) => item.writeCount > 0 && !item.discontinuous)
                  .map((item) => item.path),
        });
      },
      (error: unknown) => {
        if (disposed) return;
        // Bug 根因：turn 刚 complete 时 projection revision 仍会被后续事件推进，查询带的
        // baseRevision 会被 Agent 判为 proto.staleRevision。requestKey 不含 revision，若这里
        // 记成空列表，本轮 md/html 卡片会一直被抑制；SessionPane 已删除失败缓存并触发
        // stale recovery，稍后用最新 revision 重查即可。
        if (
          shouldResyncForStaleAuthority(error) &&
          staleRetryAttempt < STALE_FILE_CHANGES_MAX_RETRIES
        ) {
          retryTimer = setTimeout(
            () => {
              setStaleRetry({ key: requestKey, attempt: staleRetryAttempt + 1 });
            },
            STALE_FILE_CHANGES_RETRY_BASE_DELAY_MS * (staleRetryAttempt + 1),
          );
          return;
        }
        logger.warn("[AssistantPreviewCards] 读取本轮文件变更失败，仅显示正文中可直接预览的文件", {
          error: error instanceof Error ? error.message : String(error),
          rowId: target.rowId,
        });
        setLoadedChangedPaths({ key: requestKey, paths: [] });
      },
    );

    return () => {
      disposed = true;
      if (retryTimer !== undefined) clearTimeout(retryTimer);
    };
  }, [
    fetchFileChanges,
    fileChangesState,
    fileChangesVersion,
    hasChangesForRequest,
    needsFileChanges,
    requestKey,
    staleRetryAttempt,
    target,
  ]);

  const changedFilePaths =
    needsFileChanges && loadedChangedPaths?.key === requestKey
      ? loadedChangedPaths.paths
      : EMPTY_CHANGED_FILE_PATHS;

  // 先发媒体、后追加工具产物会使校验签名变化，已开始加载的播放器随即被卸载。
  // 轮头明确有变更时，一次性提交全部候选。其他回复不等待额外请求。
  const waitingForChanges = Boolean(
    needsFileChanges && target && fetchFileChanges && !hasChangesForRequest,
  );
  return useMemo(
    () =>
      canBuildCards && !waitingForChanges
        ? buildAssistantPreviewCardsFromReferences(turnText, workspacePath, fileReferences, {
            changedFilePaths,
            homePath: workspaceHomePath,
            suppressWebRemoteCards: compactForRemoteControl === true,
          })
        : [],
    [
      canBuildCards,
      waitingForChanges,
      changedFilePaths,
      compactForRemoteControl,
      fileReferences,
      turnText,
      workspaceHomePath,
      workspacePath,
    ],
  );
}
