import { memo, useContext, useEffect, useMemo, useState } from "react";
import { LoaderCircleIcon, RotateCwIcon } from "lucide-react";
import { useGloomIntl } from "@/i18n/IntlProvider.js";
import { NatsumIntegration, type NatsumSubagent } from "@/NatsumIntegration.js";
import type { MessageFileLinkTarget } from "@/components/ai-elements/message.js";
import type { CodeViewerSource } from "@/lib/codeViewer.js";
import type {
  OpenScopedSubagentSideTabRequest,
  OpenBackgroundBashSideTabRequest,
  SubagentSessionSidePaneTab,
} from "@/lib/workspaceSidePane.js";
import type { PaneWorkspaceScope } from "@/v4/paneLayoutStore.js";
import { SessionPane } from "@/v4/SessionPane.js";
import { V4PaneConversationProvider } from "@/v4/V4ConversationContext.js";

export const SubagentSessionSidePane = memo(function SubagentSessionSidePane({
  tab,
  focused,
  compactForRemoteControl = false,
  onOpenBrowserUrl,
  onOpenCodeViewer,
  onOpenFileLink,
  onOpenSubagentSession,
  onOpenBackgroundBash,
}: {
  tab: SubagentSessionSidePaneTab;
  focused: boolean;
  compactForRemoteControl?: boolean;
  onOpenBrowserUrl?: (url: string) => void;
  onOpenCodeViewer?: (source: CodeViewerSource) => void;
  onOpenFileLink?: (target: MessageFileLinkTarget) => void;
  onOpenBackgroundBash?: (request: OpenBackgroundBashSideTabRequest) => void;
  onOpenSubagentSession: (request: OpenScopedSubagentSideTabRequest) => void;
}) {
  const scope = useMemo<PaneWorkspaceScope>(
    () => ({
      workspacePath: tab.workspacePath,
      ...(tab.workspaceIdentity ? { workspaceIdentity: tab.workspaceIdentity } : {}),
      ...(tab.remoteSessionId ? { remoteSessionId: tab.remoteSessionId } : {}),
    }),
    [tab.remoteSessionId, tab.workspaceIdentity, tab.workspacePath],
  );

  const { intl } = useGloomIntl();
  const read = useContext(NatsumIntegration)?.readSubagent;
  const key = JSON.stringify([tab.workspacePath, tab.parentSessionId, tab.childSessionId]);
  const [loaded, setLoaded] = useState<{key: string; result: NatsumSubagent}>();
  const result = loaded?.key === key ? loaded.result : undefined;
  const [error, setError] = useState<string>();
  const [retry, setRetry] = useState(0);
  const { parentSessionId, childSessionId, workspacePath } = tab;
  useEffect(() => {
    if (!read || !focused) return;
    setError(undefined);
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;
    let pending = 0;
    const refresh = async () => {
      if (signal.aborted) return;
      try {
        const view = await read({ workspacePath, parentSessionId, childSessionId }, signal);
        if (signal.aborted) return;
        setLoaded({key, result: view});
        setError(undefined);
        pending = 0;
        if (view.phase !== "running") return;
      } catch (reason) {
        if (signal.aborted) return;
        if ((reason as {code?: string})?.code !== "subagent_not_ready" || ++pending >= 20) {
          setError(reason instanceof Error ? reason.message : intl.formatMessage({ id:"subagentDirectory.loadFailed" }));
          return;
        }
      }
      timer = window.setTimeout(() => void refresh(), 900);
    };
    void refresh();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [read, focused, key, parentSessionId, childSessionId, workspacePath, retry, intl]);

  if (read && (error || result?.sessionId !== childSessionId)) {
    return <div className="flex h-full items-center justify-center gap-2 text-ui-sm text-muted-foreground" role="status">
      {error ? <>{error}<button type="button" aria-label={intl.formatMessage({ id: "common.retry" })}
        onClick={() => { setError(undefined); setRetry(n => n + 1); }}>
        <RotateCwIcon size={14} />
      </button></> : <LoaderCircleIcon className="animate-spin" size={16} aria-label={intl.formatMessage({ id: "common.loading" })} />}
    </div>;
  }
  return (
    <V4PaneConversationProvider scope={scope}>
      <SessionPane
        paneId={tab.id}
        sessionId={read ? null : tab.childSessionId}
        localSubagent={read ? result : undefined}
        openTrigger="subagent"
        rootSessionId={tab.rootSessionId}
        readOnly
        allowWorkspaceFileRewind={!read}
        compactForRemoteControl={compactForRemoteControl}
        focused={focused}
        telemetryVisible={focused}
        workspacePath={tab.workspacePath}
        workspaceIdentity={tab.workspaceIdentity}
        remoteSessionId={tab.remoteSessionId}
        onOpenBrowserUrl={onOpenBrowserUrl}
        onOpenCodeViewer={onOpenCodeViewer}
        onOpenFileLink={onOpenFileLink}
        onOpenSubagentSession={onOpenSubagentSession}
        onOpenBackgroundBash={onOpenBackgroundBash}
      />
    </V4PaneConversationProvider>
  );
});
